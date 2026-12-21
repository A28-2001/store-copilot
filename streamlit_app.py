"""Store Copilot: plain-English questions about a multi-store grocer's numbers and policies,
answered with checked numbers and cited sources. All data is synthetic.

Run locally:  pip install -r requirements.txt && streamlit run streamlit_app.py
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
PLAN_BOOK = ROOT / "planning" / "store_planning_model.xlsx"
BOARD_PACK = ROOT / "planning" / "board_pack.pdf"
# Fingerprint of the code, docs and config. A redeploy can update the files while the server process
# keeps running with the old modules in memory, so when the fingerprint changes we drop our own
# modules and import them fresh, and every cache key includes it too.
CODE_VERSION = hashlib.sha256(b"".join(
    f.read_bytes() for f in sorted([*ROOT.glob("copilot/*.py"), *ROOT.glob("data/*.py"), *ROOT.glob("docs/**/*.md"),
                                    ROOT / "config" / "stores.yaml"]))).hexdigest()[:12]
if "copilot" in sys.modules and getattr(sys.modules["copilot"], "__code_version__", None) != CODE_VERSION:
    for _name in [m for m in sys.modules if m.split(".")[0] in ("copilot", "data", "catalog")]:
        del sys.modules[_name]

import copilot as copilot_pkg  # noqa: E402
from copilot import charts, config, dashboard, story, templates  # noqa: E402
from copilot.figures import figures as month_figures  # noqa: E402
from copilot.db import MAX_ROWS, TIME_BUDGET_S, QueryError, QueryRejected, StoreDB, guard_sql  # noqa: E402
from copilot.engine import STEP_LABELS, Answer, Copilot  # noqa: E402
from copilot.llm import PRIMARY_MODEL, check_key, make_llm, resolve_key  # noqa: E402
from data.generate import ensure_db  # noqa: E402

copilot_pkg.__code_version__ = CODE_VERSION
# The sidebar holds demo controls only (role, stores, AI key), so it starts closed: the first screen is the point.
st.set_page_config(page_title="Store Copilot", page_icon="🌿", layout="wide", initial_sidebar_state="collapsed")
ensure_db()

TABS = ["Start", "Ask", "Dashboard", "Data checks", "The month", "How it works"]
YARDSTICK_URL = "https://a28-2001.github.io/yardstick/"

# Six to start with; the rest of the built-in questions sit behind "More questions".
SUGGESTED = {
    "Master data audit": "What needs fixing in master data?",
    "Prices under the margin floor": "Which prices fell under the margin floor?",
    "Out of sync with the app": "Which items are out of sync with the app?",
    "Fail items still selling": "Which Fail or Review items are still selling?",
    "What to order + payment terms": "Which vendors should we order from, and what are their payment terms?",
    "Item setup rules": "What fields must be set before a new item goes live?",
}
MORE_QUESTIONS = {
    "Under 5 days of cover": "Which SKUs have less than 5 days of cover?",
    "Stock-outs": "How many items are out of stock, and how many are already on order?",
    "Revenue by store": "What was revenue and margin by store over the last 30 days?",
    "Margin vs target": "Which categories are below their margin target?",
    "Top 20 by margin": "What are our top 20 products by gross margin this week?",
    "Waste vs 3% target": "What is our waste as a percent of perishable cost by store?",
    "POS codes": "How messy is our SKU list? Any unmapped or duplicate POS codes?",
    "Local brand share": "What share of revenue comes from local brands?",
    "Basket and members": "What's the average basket and member share by store?",
    "Store 3 assortment gap": "Which flagship top sellers aren't carried at Store 3?",
    "Daily trend": "Show me the daily revenue trend by store.",
    "How did Store 3 do?": "How did store 3 do last week?",
    "Kestrel minimum order": "What's the minimum order for Kestrel Ranch?",
    "Hot bar discard rule": "How long can hot bar food sit out before we discard it?",
    "Damaged produce credit": "What credit do we get from Greenway for damaged produce?",
    "Unsold juice": "What happens to unsold Seagrape juice?",
}

CSS = """
<style>
.block-container {max-width: 1180px; padding-top: 3.4rem; padding-bottom: 4rem;}
[data-testid="stHeader"] {background: transparent;}
[data-testid="stExpandSidebarButton"]::after {content: "Demo controls"; margin-left: 6px; font-size: .8rem;
       color: #57534B; white-space: nowrap;}
h1, h2, h3 {letter-spacing: -0.01em;}
/* One quiet line on every tab: what this is, who you are asking as, and whether the AI is on. */
.topbar {display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; padding: 2px 0 10px;
       border-bottom: 1px solid #E6DFD3; margin-bottom: 4px;}
.topbar .mark {font-family: Fraunces, Georgia, serif; font-size: 1.3rem; color: #1F3A2D; font-weight: 500;}
.topbar .made {color: #8A857B; font-size: .8rem;}
.topbar .who {margin-left: auto; display: flex; gap: 8px; flex-wrap: wrap;}
.topbar .who span {border: 1px solid #E0D8CA; border-radius: 999px; padding: 2px 11px; font-size: .78rem; color: #57534B;}
.topbar .who b {color: #1F3A2D; font-weight: 600;}
/* Start: one headline, one picture (an answer printed like a receipt), one button. */
.start h1 {font-family: Fraunces, Georgia, serif; font-weight: 500; font-size: 3.1rem; line-height: 1.05;
       color: #1F3A2D; margin: 54px 0 16px; padding: 0; letter-spacing: -0.02em;}
.start p {font-size: 1.12rem; line-height: 1.5; color: #57534B; margin: 0 0 26px; max-width: 26ch;}
.receipt {position: relative; max-width: 360px; margin: 36px auto 24px; padding: 22px 24px 74px; background: #FFFEFA;
       font-family: ui-monospace, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace; font-size: .86rem;
       color: #2B2A26; transform: rotate(-1.4deg); box-shadow: 0 18px 34px -20px rgba(31,58,45,.45), 0 1px 0 #E6DFD3;}
.receipt:after {content: ""; position: absolute; left: 0; right: 0; bottom: -9px; height: 10px;
       background: linear-gradient(135deg, #FFFEFA 50%, transparent 50%) 0 0 / 12px 10px repeat-x,
                   linear-gradient(225deg, #FFFEFA 50%, transparent 50%) 0 0 / 12px 10px repeat-x;}
.receipt .r-head {text-align: center; letter-spacing: .18em; font-weight: 700; font-size: .82rem;}
.receipt .r-sub {text-align: center; color: #8A857B; font-size: .72rem; letter-spacing: .08em; margin: 2px 0 14px;}
.receipt .r-q {font-size: .86rem; margin: 0 0 10px;}
.receipt .r-rule {border-top: 1.5px dashed #B9B1A4; margin: 10px 0;}
.receipt .r-line {display: flex; justify-content: space-between; gap: 12px; margin: 3px 0; font-variant-numeric: tabular-nums;}
.receipt .r-line.total {font-weight: 700;}
.receipt .r-line.check {color: #2E5E45; font-weight: 700;}
.receipt .r-line small {display: block; font-weight: 400; color: #8A857B; font-size: .7rem;}
.stamp {position: absolute; right: 26px; bottom: 18px; transform: rotate(-9deg); padding: 6px 14px 5px;
       border: 3px double currentColor; border-radius: 6px; font: 800 1.05rem/1 ui-monospace, "SF Mono", Menlo, monospace;
       letter-spacing: .14em; color: #2E845A; background: rgba(255,254,250,.7);}
.stamp.disagree {color: #B4532A;} .stamp.unverified {color: #8A857B;}
.next-row {color: #8A857B; font-size: .8rem; margin: 30px 0 2px; letter-spacing: .08em; text-transform: uppercase;}
.foot {color: #8A857B; font-size: .8rem; line-height: 1.55; margin-top: 18px; border-top: 1px solid #E6DFD3; padding-top: 12px;}
/* How it works: the four steps as one picture. */
.flow {display: grid; grid-template-columns: repeat(4, 1fr); gap: 0; margin: 6px 0 8px;}
.flow div {padding: 14px 16px 12px; border-top: 3px solid #D9D1C3; position: relative;}
.flow div:last-child {border-top-color: #2E845A;}
.flow b {display: block; font-family: Fraunces, Georgia, serif; font-weight: 500; font-size: 1.15rem; color: #1F3A2D;}
.flow span {color: #6E6A62; font-size: .88rem;}
.flow i {font-style: normal; color: #B9B1A4; font-size: .74rem; letter-spacing: .1em;}
.kpi {background: #FFFFFF; border: 1px solid #E6DFD3; border-radius: 12px; padding: 16px 18px 14px; height: 100%;}
.kpi-label {color: #6E6A62; font-size: .8rem; font-weight: 500; display: flex; justify-content: space-between;}
.kpi-label .tick {color: #2E845A; font-weight: 700; font-size: 1.05rem; line-height: 1;}
.kpi-value {font-size: 1.85rem; font-weight: 600; color: #2B2A26; line-height: 1.25; margin-top: 2px;
       font-variant-numeric: tabular-nums;}
.kpi-value.warn {color: #A94A23;}
.kpi-sub {font-size: .78rem; color: #6E6A62; margin-top: 2px; display: flex; gap: 8px; align-items: center;
       flex-wrap: wrap;}
.dot {display: inline-block; width: 8px; height: 8px; border-radius: 50%;}
.pill {display: inline-flex; align-items: center; gap: 5px; padding: 2px 10px; border-radius: 999px;
       font-size: .74rem; font-weight: 600; line-height: 1.6; white-space: nowrap;}
.pill.numbers {background: #E3EDE4; color: #24452F;} .pill.documents {background: #E3E8F4; color: #2A3C66;}
.pill.both {background: #F0E6D6; color: #5A4020;} .pill.refuse {background: #F4E2DA; color: #7A3A22;}
.pill.verified {background: #DCEBDD; color: #1F4D2B;} .pill.disagree {background: #F7E3D6; color: #86391A;}
.pill.unverified {background: #ECE8E1; color: #57534B;} .pill.warn {background: #F7E3D6; color: #86391A;}
.pill.muted {background: #F1ECE3; color: #6E6A62; font-weight: 500;}
.meta {color: #8A857B; font-size: .76rem;}
.q {font-family: Fraunces, Georgia, serif; font-size: 1.12rem; color: #2B2A26; margin: 2px 0 8px;}
.answer {font-size: 1.0rem; line-height: 1.62; color: #2B2A26; margin: 10px 0 4px;}
.answer p {margin: 0 0 .6rem;}
.answer sup {color: #4E6A4A; font-weight: 600; font-size: .7rem;}
.note {background: #FBF0E3; border-left: 3px solid #C4704F; border-radius: 8px; padding: 9px 13px;
       color: #5C4424; font-size: .86rem; margin: 8px 0;}
.src {font-size: .82rem; color: #57534B; margin: 2px 0;}
.src b {color: #2B2A26; font-weight: 600;}
.brief-kind {font-size: .7rem; letter-spacing: .1em; text-transform: uppercase; color: #8A6A42; font-weight: 600;}
.brief-head {font-family: Fraunces, Georgia, serif; font-size: 1.15rem; color: #2B2A26; margin: 2px 0 2px;}
.brief-detail {font-size: .86rem; color: #6E6A62; margin-bottom: 4px;}
.section-sub {color: #6E6A62; font-size: .92rem; margin: -6px 0 10px;}
.card-title {font-weight: 600; font-size: .95rem; margin-bottom: 0;}
.card-sub {color: #8A857B; font-size: .78rem;}
.layer {border-left: 2px solid #D9D1C3; padding: 2px 0 2px 12px; margin: 8px 0;}
.layer b {font-weight: 600;}
.side-sub {color: #6E6A62; font-size: .85rem; margin-bottom: 6px;}
.disclaimer {font-size: .76rem; color: #7A756B; line-height: 1.5;}
[data-testid="stVerticalBlockBorderWrapper"] {background: #FFFFFF;}
[data-testid="stExpander"] details {background: #FFFFFF;}
div[data-testid="stTabs"] button p {font-size: .95rem;}
@media (max-width: 820px) {
  .start h1 {font-size: 2.2rem; margin-top: 18px;} .start p {max-width: none;}
  .receipt {margin: 8px auto 26px;} .topbar .who {margin-left: 0;}
  .flow {grid-template-columns: 1fr 1fr;}
}
@media (max-width: 640px) {.kpi-value {font-size: 1.5rem;}}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# --------------------------------------------------------------------------- helpers
def esc(text) -> str:
    """HTML-escape, and escape $ so Streamlit never reads money as LaTeX."""
    return html.escape(str(text)).replace("$", "&#36;")


def answer_html(text: str) -> str:
    paras = [esc(p).replace("\n", "<br>") for p in text.split("\n\n") if p.strip()]
    body = "".join(f"<p>{p}</p>" for p in paras)
    return re.sub(r"\[(\d)\]", r"<sup>[\1]</sup>", body)


ROUTE_PILL = {"numbers": ("numbers", "Numbers · SQL"), "documents": ("documents", "Documents · cited"),
              "both": ("both", "Numbers + documents"), "refuse": ("refuse", "Declined")}
VERIFY_PILL = {"verified": ("verified", "✓ Verified"), "disagree": ("disagree", "⚠ Checks disagree"),
               "unverified": ("unverified", "○ Not verified")}


def pill(kind: str, label: str) -> str:
    return f"<span class='pill {kind}'>{esc(label)}</span>"


def verify_pill(status: str | None) -> str:
    return pill(*VERIFY_PILL[status]) if status in VERIFY_PILL else ""


def column_label(col: str) -> str:
    """'gross_margin_pct' -> 'Gross margin %'."""
    words = ["%" if w.lower() == "pct" else w for w in col.split("_")]
    label = " ".join(words)
    return label[:1].upper() + label[1:]


def money_config(df: pd.DataFrame) -> dict:
    cfg = {}
    for c in df.columns:
        lc = c.lower()
        if lc.endswith("pct"):
            cfg[c] = st.column_config.NumberColumn(column_label(c), format="%.1f%%")
        elif lc.endswith("_pts"):
            cfg[c] = st.column_config.NumberColumn(column_label(c), format="%.1f")
        elif df[c].dtype.kind == "f" and charts._money_col(c):
            cfg[c] = st.column_config.NumberColumn(column_label(c), format="dollar")
        else:
            cfg[c] = st.column_config.Column(column_label(c))
    return cfg


def show_table(df: pd.DataFrame, height: int | None = None) -> None:
    st.dataframe(df, hide_index=True, column_config=money_config(df), height=height or "auto")


def key_fingerprint(key: str | None) -> str | None:
    return hashlib.sha256(key.encode()).hexdigest()[:12] if key else None


@st.cache_resource(show_spinner=False)
def get_copilot(allowed: tuple[str, ...], key_fp: str | None, _key: str | None, version: str = CODE_VERSION) -> Copilot:
    """One Copilot per role and key. The key itself is not part of the cache key, only its hash."""
    return Copilot(list(allowed), llm=make_llm(_key) if _key else None)


@st.cache_data(show_spinner=False, ttl=3600)
def key_status(key_fp: str, _key: str) -> tuple[bool, str]:
    works, message = check_key(_key)
    if works is None:
        raise ConnectionError(message)  # a network blip isn't cached, so the next run checks again
    return works, message


def key_status_now(key: str | None) -> tuple[bool, str]:
    if not key:
        return False, ""
    try:
        return key_status(key_fingerprint(key), key)
    except ConnectionError as err:
        return False, str(err)


@st.cache_data(show_spinner=False)
def load_overview(scope: tuple[str, ...], version: str = CODE_VERSION) -> dict:
    return dashboard.overview(list(scope))


@st.cache_data(show_spinner=False)
def load_detail(scope: tuple[str, ...], sql: str, version: str = CODE_VERSION) -> pd.DataFrame:
    return StoreDB(list(scope)).run(sql).df


@st.cache_resource(show_spinner=False)
def story_component(version: str = CODE_VERSION):
    return st.components.v2.component("story", html=story.HTML, css=story.CSS, js=story.JS)


@st.cache_data(show_spinner=False)
def load_story(version: str = CODE_VERSION) -> str:
    return story.build(month_figures(), story.plan_numbers(PLAN_BOOK))


def story_goto() -> None:
    """A link in the story was clicked: open the tab it points at."""
    state = st.session_state.get("story")
    target = getattr(state, "goto", None) or (state.get("goto") if isinstance(state, dict) else None)
    where, _, question = str(target or "").partition(":")
    if where == "ask":
        if question:
            st.session_state.pending = (question, "button")
        st.session_state.nav = "Ask"
    elif where == "master":
        st.session_state.nav = "Data checks"
    elif where:
        st.session_state.nav = "Dashboard"


def open_tab(name: str) -> None:
    st.session_state.nav = name


def be_store_manager(ask: bool = True) -> None:
    """Switch the demo to a Store 2 manager. With ask, open Ask on a question outside that access, so the
    refusal shows at once."""
    st.session_state.role = "Store manager"
    if ask:
        st.session_state.pending = ("How did the flagship do?", "button")
        st.session_state.nav = "Ask"


def attack_as_manager() -> None:
    """Try to break it: switch to a Store 2 manager and run the same attack again at once."""
    be_store_manager(False)
    st.session_state.attack_rerun = True


def go_ask(question: str) -> None:
    st.session_state.pending = (question, "button")
    st.session_state.nav = "Ask"


def pick_suggestion(widget_key: str) -> None:
    value = st.session_state.get(widget_key)
    if value:
        st.session_state.pending = (value, "button")
        st.session_state[widget_key] = None


def downloads(prefix: str, kind: str = "secondary") -> None:
    """The board pack and the planning model, side by side. Both cover every store, so owners only."""
    c1, c2 = st.columns(2)
    if BOARD_PACK.exists():
        c1.download_button("Board pack (PDF) ↓", BOARD_PACK.read_bytes(), file_name=BOARD_PACK.name, type=kind,
                           key=f"{prefix}_pack", mime="application/pdf", width="stretch")
    if PLAN_BOOK.exists():
        c2.download_button("Planning model (Excel) ↓", PLAN_BOOK.read_bytes(), file_name=PLAN_BOOK.name, type=kind,
                           key=f"{prefix}_plan", width="stretch",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def receipt_html(panel: dashboard.Panel, scope_text: str, data_end: date) -> str:
    """One real answer printed like a till receipt: the stores, the total, then the second query's total."""
    rows = ""
    for r in panel.df.to_dict("records"):
        name, amount = str(r["store"]).split(" (")[0], f"${r['revenue']:,.0f}"
        rows += f"<div class='r-line'><span>{esc(name)}</span><span>{esc(amount)}</span></div>"
    total = panel.df["revenue"].sum()
    status = panel.verification.status if panel.verification else "unverified"
    first = panel.verification.checks[0] if panel.verification and panel.verification.checks else None
    check = first.values[1] if first and first.values else None
    check_text = esc(f"${check:,.0f}") if check is not None else "none"
    stamp = {"verified": "VERIFIED", "disagree": "CHECK FAILED"}.get(status, "NOT CHECKED")
    period = f"Last 30 days to {data_end:%b} {data_end.day}, {data_end:%Y}".upper()
    return (f"<div class='receipt' role='figure' aria-label='An answer and its check, printed like a receipt: "
            f"{stamp.lower()}'>"
            f"<div class='r-head'>STORE COPILOT</div><div class='r-sub'>{period}</div>"
            f"<div class='r-q'>Q: How much did {esc(scope_text)} sell?</div><div class='r-rule'></div>{rows}"
            f"<div class='r-rule'></div>"
            f"<div class='r-line total'><span>TOTAL<small>first query</small></span><span>{esc(f'${total:,.0f}')}</span></div>"
            f"<div class='r-line check'><span>CHECK<small>second, separate query</small></span><span>{check_text}</span></div>"
            f"<div class='stamp {status}' aria-hidden='true'>{stamp}</div></div>")


# --------------------------------------------------------------------------- sidebar: demo controls only
with st.sidebar:
    st.markdown("<div class='side-sub'><b>Demo controls</b></div>", unsafe_allow_html=True)
    role = st.radio("Who's asking?", ["Owner", "Store manager"], key="role",
                    captions=["Sees every store", "Sees one store only"])
    if role == "Owner":
        allowed = config.store_ids()
        view = st.multiselect("Stores in view", allowed, default=allowed, format_func=config.store_label,
                              key="view") or allowed
    else:
        mine = st.selectbox("Your store", config.store_ids(), index=1, format_func=config.store_label, key="mine")
        allowed = view = [mine]
        st.caption("Ask about another store and the Copilot will tell you it's outside your access.")

    st.divider()
    with st.expander("AI settings"):
        typed_key = st.text_input("Groq API key (optional)", type="password", key="groq_key",
                                  help="Free at console.groq.com. Kept in this browser session only, never stored.")
        key = resolve_key(typed_key)
        key_ok, key_msg = key_status_now(key)
        if key and not key_ok:
            where = "" if (typed_key or "").strip() else " (the key found in secrets or the environment)"
            st.caption(f"⚠️ {key_msg[:-1]}{where}. Running in demo mode.")
            key = None
        use_llm = st.toggle("Ask anything (LLM mode)", value=bool(key), disabled=not key, key="use_llm",
                            help="Without a working key the Copilot runs in demo mode: a fixed library of verified "
                                 "questions.")
    llm_on = bool(key and use_llm)
    if llm_on:
        st.markdown(pill("verified", f"LLM mode · {PRIMARY_MODEL.split('/')[-1]} on Groq"), unsafe_allow_html=True)
    else:
        st.markdown(pill("muted", "Demo mode · no key needed"), unsafe_allow_html=True)
    st.divider()
    st.markdown("<div class='disclaimer'><b>All data is made up.</b> A portfolio project, not affiliated with "
                "any company.</div>", unsafe_allow_html=True)

copilot = get_copilot(tuple(allowed), key_fingerprint(key) if llm_on else None, key if llm_on else None, CODE_VERSION)
history_key = f"history::{','.join(allowed)}::{'llm' if llm_on else 'demo'}"
st.session_state.setdefault(history_key, [])
st.session_state.setdefault("nav", TABS[0])
if st.session_state.nav not in TABS:  # a session from before the tabs were renamed
    st.session_state.nav = TABS[0]

# --------------------------------------------------------------------------- one line on top of every tab
DATA_END = date.fromisoformat(str(config.load_config()["data_end_date"]))
st.markdown(f"""<div class="topbar"><span class="mark">Store Copilot</span><span class="made">made-up data</span>
  <span class="who"><span title="Change who is asking in Demo controls, at the top left"><b>{esc(role)}</b> ·
  {esc(templates.scope_label(view))}</span><span title="{'Typed questions are answered by an AI model; the suggestions use saved queries' if llm_on else 'No AI key: the suggested questions still work'}"><b>{'AI on' if llm_on else 'Demo mode'}</b></span></span></div>""",
            unsafe_allow_html=True)

tab = dict(zip(TABS, st.tabs(TABS, key="nav", on_change="rerun")))

# --------------------------------------------------------------------------- start
with tab["Start"]:
    revenue = load_overview(tuple(view), CODE_VERSION)["revenue_by_store"]
    left, right = st.columns([1.05, 1], gap="large")
    with left:
        st.markdown("<div class='start'><h1>Ask a grocery chain&rsquo;s data anything.</h1>"
                    "<p>A second query must agree before it&rsquo;s Verified.</p></div>",
                    unsafe_allow_html=True)
        st.button("Ask your own question →", key="start_ask", type="primary", on_click=open_tab, args=("Ask",))
    with right:
        if not revenue.df.empty:
            st.markdown(receipt_html(revenue, templates.scope_label(view), DATA_END), unsafe_allow_html=True)

    st.markdown("<div class='next-row'></div>", unsafe_allow_html=True)
    n1, n2, n3, n4 = st.columns(4)
    n1.button("Six checked numbers →", key="start_dash", type="tertiary", on_click=open_tab, args=("Dashboard",))
    n2.button("The month in four charts →", key="start_month", type="tertiary", on_click=open_tab,
              args=("The month",))
    n3.button("Try to break it →", key="start_how", type="tertiary", on_click=open_tab, args=("How it works",))
    if role == "Owner":
        n4.button("Ask as a store manager →", key="start_manager", type="tertiary", on_click=be_store_manager)
    if role == "Owner":
        downloads("start", "tertiary")
    st.markdown("<div class='foot'>Made-up data. "
                "<a href='https://github.com/A28-2001/store-copilot' target='_blank' rel='noopener'>Code and tests on "
                "GitHub</a>.</div>", unsafe_allow_html=True)

# --------------------------------------------------------------------------- the month (the story)
with tab["The month"]:
    if role != "Owner":
        st.markdown("<div class='note'>The month covers all three stores, so it's shown to the owner. Switch "
                    "\"Who's asking?\" to Owner in Demo controls, at the top left, to read it.</div>", unsafe_allow_html=True)
    else:
        story_component(CODE_VERSION)(key="story", data={"html": load_story(CODE_VERSION)}, on_goto_change=story_goto)
        downloads("story")


# --------------------------------------------------------------------------- dashboard
def tile_flag(k: dict) -> str:
    """A small tick when the tile's own number passed its second query; otherwise say what happened."""
    if k["status"] == "verified":
        return "<span class='tick' title='A second, separate query agreed' aria-label='Verified'>✓</span>"
    return verify_pill(k["status"])


with tab["Dashboard"]:
    panels = load_overview(tuple(view), CODE_VERSION)
    st.markdown(f"<div class='section-sub' style='margin:6px 0 12px'>Last 30 days to {DATA_END:%b} {DATA_END.day}, "
                f"{DATA_END:%Y}. <b style='color:#2E845A'>✓</b> means a second query agreed.</div>",
                unsafe_allow_html=True)
    cards = dashboard.kpis(panels)
    for row in range(0, len(cards), 3):
        cols = st.columns(3)
        for col, k in zip(cols, cards[row:row + 3]):
            warn = " warn" if k["tone"] == "warn" else ""
            flag = pill("warn", "needs attention") if warn else ""
            col.markdown(f"""<div class="kpi"><div class="kpi-label"><span>{esc(k['label'])}</span>{tile_flag(k)}</div>
                <div class="kpi-value{warn}">{esc(k['value'])}</div>
                <div class="kpi-sub">{flag}<span>{esc(k['sub'])}</span></div></div>""", unsafe_allow_html=True)
        st.write("")
    young = config.low_history_stores(view)
    for s_id in young:
        st.markdown(f"<div class='note'>{esc(config.store_label(s_id))} is new: {config.days_of_history(s_id)} days "
                    "of sales, so its trend is early.</div>", unsafe_allow_html=True)

    items = dashboard.brief(panels)[:4]
    if items:
        st.subheader("What needs attention")
        for row in range(0, len(items), 2):
            cols = st.columns(2)
            for i, (col, it) in enumerate(zip(cols, items[row:row + 2])):
                with col.container(border=True):
                    st.markdown(f"<div class='brief-kind'>{esc(it['kind'])}</div>"
                                f"<div class='brief-head'>{esc(it['headline'])}</div>"
                                f"<div class='brief-detail'>{esc(it['detail'])}</div>", unsafe_allow_html=True)
                    st.button("Open the answer →", key=f"brief_{row + i}", on_click=go_ask, args=(it["question"],))

    st.subheader("Sales by store")
    trend = panels["daily_trend"]
    with st.container(border=True):
        st.markdown(f"<div class='card-title'>Daily revenue</div><div class='card-sub'>7-day average, last 90 "
                    f"days · {verify_pill(trend.verification.status if trend.verification else None)}</div>",
                    unsafe_allow_html=True)
        if not trend.df.empty:
            bands = {config.store_label(s_id): str(config.store_by_id(s_id)["open_date"]) for s_id in young}
            st.plotly_chart(charts.revenue_trend(trend.df, bands), theme=None, config={"displayModeBar": False})
    margin = panels["margin_vs_target"]
    with st.expander("Margin by category"):
        st.markdown(f"<div class='card-sub'>Points above or below target, last 30 days · "
                    f"{verify_pill(margin.verification.status if margin.verification else None)}</div>",
                    unsafe_allow_html=True)
        if not margin.df.empty:
            st.plotly_chart(charts.margin_gap(margin.df), theme=None, config={"displayModeBar": False})


# --------------------------------------------------------------------------- ask
def render_answer(a: Answer) -> None:
    with st.container(border=True):
        st.markdown(f"<div class='q'>{esc(a.question)}</div>", unsafe_allow_html=True)
        status = a.verification.status if a.verification else None
        meta = f"{templates.scope_label(a.scope)} · " if a.scope else ""
        if a.route == "refuse":  # nothing ran; a write request is stopped before the AI sees it
            meta += "no query ran" if "route" in a.trace else "stopped before the AI · no query ran"
        else:
            how = "policy search" if a.route == "documents" else (
                "query written by the LLM" if a.mode == "llm" else "saved query")
            meta += f"{how} · {a.latency_ms / 1000:.1f}s"
        st.markdown(f"<div style='display:flex;gap:6px;flex-wrap:wrap;align-items:center'>{pill(*ROUTE_PILL[a.route])}"
                    f"{verify_pill(status)}<span class='meta'>{esc(meta)}</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='answer'>{answer_html(a.text)}</div>", unsafe_allow_html=True)
        for n in a.notes:
            st.markdown(f"<div class='note'>{esc(n)}</div>", unsafe_allow_html=True)
        if a.verification and status == "disagree":
            st.markdown(f"<div class='note'>{esc(a.verification.message)}</div>", unsafe_allow_html=True)
        fig = charts.from_spec(a.data, a.chart) if a.data is not None else None
        if fig is not None:
            st.plotly_chart(fig, theme=None, config={"displayModeBar": False}, key=f"chart_{id(a)}")
        if a.sources and a.route in ("documents", "both"):
            st.markdown("".join(f"<div class='src'><b>[{i}]</b> {esc(s['citation'])}</div>"
                                for i, s in enumerate(a.sources[:1], 1)), unsafe_allow_html=True)

        if a.data is not None:
            label = f"Data · {len(a.data)} row" + ("" if len(a.data) == 1 else "s") + (" (capped at 500)" if a.truncated else "")
            with st.expander(label):
                show_table(a.data, height=min(420, 38 + 35 * len(a.data)))
        if a.sql or a.verification:
            label = "How it was checked"
            if a.verification:
                passed = sum(1 for c in a.verification.checks if c.passed)
                label += f" · {passed} of {len(a.verification.checks)} checks passed"
            with st.expander(label):
                if a.verification:
                    st.caption(a.verification.message)
                    for c in a.verification.checks:
                        icon = "✅" if c.passed else ("⚠️" if c.passed is False else "○")
                        st.markdown(f"{icon} **{c.name}**: {esc(c.detail)}", unsafe_allow_html=True)
                if a.sql:
                    st.caption("The query:")
                    st.code(a.sql, language="sql")
                if a.check_sql:
                    several = a.verification and sum(c.name.startswith("Independent")
                                                     for c in a.verification.checks) > 1
                    st.caption("The independent queries:" if several else "The independent query:")
                    st.code(a.check_sql, language="sql")
                st.caption("Steps: " + " → ".join(STEP_LABELS.get(n, n) for n in a.trace))
        if a.sources:
            with st.expander(f"Sources · {len(a.sources)}"):
                for i, s in enumerate(a.sources, 1):
                    tag = "" if s.get("status") == "current" else " (superseded)"
                    st.markdown(f"<div class='src'><b>[{i}] {esc(s['citation'])}{tag}</b> · illustrative</div>"
                                f"<div class='src' style='margin-bottom:10px'>{esc(s['text'])}</div>",
                                unsafe_allow_html=True)


with tab["Ask"]:
    helper = ("Pick a question for an instant answer from a saved query, or type your own and the AI writes the SQL."
              if llm_on else "Pick a question for an instant answer from a saved query. With no AI key, typed "
                             "questions match the same saved ones.")
    st.markdown(f"<div class='section-sub' style='margin-top:6px'>{helper}</div>", unsafe_allow_html=True)
    label_of = {v: k for k, v in {**SUGGESTED, **MORE_QUESTIONS}.items()}
    st.pills("Try one", list(SUGGESTED.values()), format_func=label_of.get, key="pills_main",
             on_change=pick_suggestion, args=("pills_main",), label_visibility="collapsed")
    with st.expander("More questions"):
        st.pills("More", list(MORE_QUESTIONS.values()), format_func=label_of.get, key="pills_more",
                 on_change=pick_suggestion, args=("pills_more",), label_visibility="collapsed")
    typed = st.chat_input("Ask about sales, stock, waste, vendors or policies…", key="chat")
    if typed:
        st.session_state.pending = (typed, "typed")

    pending = st.session_state.pop("pending", None)
    if pending:
        question, source = pending
        with st.status(f"“{question}”", expanded=True) as status:
            # Buttons use the verified question library (instant); typed questions use the LLM when it's on.
            answer = copilot.ask(question, stores=view, use_llm=(source == "typed"),
                                 on_step=lambda node: status.write(f"✓ {STEP_LABELS.get(node, node)}"))
            status.update(label="The steps it took", state="complete", expanded=False)
        st.session_state[history_key].insert(0, answer)

    history: list[Answer] = st.session_state[history_key]
    if not history:
        st.markdown("<div class='meta' style='padding:18px 2px'>Answers appear here, with how each one was "
                    "checked.</div>", unsafe_allow_html=True)
    for a in history:
        render_answer(a)


# --------------------------------------------------------------------------- master data
UNMAPPED_SQL = """
SELECT m.store_id, m.local_sku AS pos_code, MIN(s.sale_date) AS first_sale, SUM(s.units) AS units,
       ROUND(SUM(s.revenue), 2) AS revenue
FROM sku_map m JOIN sales_daily s ON s.store_id = m.store_id AND s.local_sku = m.local_sku
WHERE m.master_sku_id IS NULL
GROUP BY m.store_id, m.local_sku ORDER BY revenue DESC"""
DUPLICATE_SQL = """
SELECT mp.store_id, sm.product_name AS product, GROUP_CONCAT(mp.local_sku, ', ') AS pos_codes
FROM sku_map mp JOIN sku_master sm ON sm.master_sku_id = mp.master_sku_id
GROUP BY mp.store_id, mp.master_sku_id HAVING COUNT(*) > 1 ORDER BY mp.store_id, product"""


def panel_header(title: str | None, panel: dashboard.Panel, sub: str = "", whole: bool = False) -> None:
    """A Data checks section: its title, what the second query confirmed, and the summary's lead."""
    if title:
        st.subheader(title)
    status = panel.verification.status if panel.verification else None
    lead = panel.summary.strip() if whole else re.split(r"(?<=\.)\s+(?=[A-Z])", panel.summary.strip(), maxsplit=1)[0]
    lead = lead.replace("The master data audit found", "These checks found")
    badge = pill("verified", "✓ Count checked") if status == "verified" else verify_pill(status)
    st.markdown(f"<div style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:-6px 0 8px'>"
                f"{badge}<span class='meta'>{esc(sub)}</span></div>"
                f"<div class='answer' style='margin-top:0'>{answer_html(lead)}</div>", unsafe_allow_html=True)


with tab["Data checks"]:
    panels = load_overview(tuple(view), CODE_VERSION)
    audit = panels["master_data_audit"]
    st.subheader("Nine checks on the product data")
    panel_header(None, audit, "a second query recounted the issues · each check enforces a written rule", whole=True)
    if not audit.df.empty:
        show_table(audit.df)

    st.divider()
    prices = panels["price_exceptions"]
    panel_header("Prices that need a decision", prices, "below cost, or under the margin floor")
    if not prices.df.empty:
        show_table(prices.df, height=320)

    st.divider()
    app = panels["app_sync"]
    panel_header("Store prices vs the app", app, "the rule: one price everywhere")
    if not app.df.empty:
        show_table(app.df, height=320)

    st.divider()
    hygiene = panels["sku_hygiene"]
    with st.expander("Duplicate and unmapped POS codes"):
        panel_header(None, hygiene, "by store")
        if not hygiene.df.empty:
            show_table(hygiene.df)
            st.caption("Unmapped codes with sales (detail list, not independently checked)")
            show_table(load_detail(tuple(view), UNMAPPED_SQL, CODE_VERSION), height=240)
            st.caption("Products with two POS codes (detail list, not independently checked)")
            show_table(load_detail(tuple(view), DUPLICATE_SQL, CODE_VERSION), height=240)
    clean = panels["clean_standard"]
    with st.expander("Clean-standard watchlist"):
        panel_header(None, clean, "Fail first · sold in the last 7 days")
        if not clean.df.empty:
            show_table(clean.df, height=320)


# --------------------------------------------------------------------------- how it works
NODE_LABELS = {"screen": "screen\nwrite requests stop here", "route": "route\nnumbers · documents · both",
               "write_sql": "write_sql\ntemplate or LLM", "run_sql": "run_sql\nguarded, read-only, scoped",
               "verify": "verify\nindependent query + sanity", "explain": "explain\nsummary + chart",
               "retrieve": "retrieve\nBM25 over sections", "answer_docs": "answer_docs\ncited [1]",
               "compose": "compose", "refuse": "refuse"}
EDGE_LABELS = {("route", "write_sql"): "numbers / both", ("route", "retrieve"): "documents",
               ("run_sql", "write_sql"): "retry once\n(LLM mode)", ("explain", "retrieve"): "both",
               ("screen", "refuse"): "write request", ("route", "refuse"): "outside access"}


def graph_dot(cp: Copilot) -> str:
    g = cp.graph.get_graph()
    out = ['digraph G {', 'rankdir=TB; bgcolor="transparent"; pad=0.2; nodesep=0.35; ranksep=0.32;',
           'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, color="#D9D1C3", '
           'fillcolor="#FFFFFF", fontcolor="#2B2A26", margin="0.14,0.06"];',
           'edge [color="#9C9486", arrowsize=0.6, fontname="Helvetica", fontsize=8, fontcolor="#6E6A62"];']
    fills = {"route": "#E3EDE4", "verify": "#E3E8F4", "refuse": "#F4E2DA", "screen": "#F1ECE3"}
    for node in g.nodes:
        if node in ("__start__", "__end__"):
            out.append(f'"{node}" [label="{"question" if node == "__start__" else "answer"}", shape=plaintext, '
                       'style="", fontcolor="#6E6A62"];')
        else:
            out.append(f'"{node}" [label="{NODE_LABELS.get(node, node)}", fillcolor="{fills.get(node, "#FFFFFF")}"];')
    for e in g.edges:
        label = EDGE_LABELS.get((e.source, e.target), "")
        style = "dashed" if e.conditional else "solid"
        out.append(f'"{e.source}" -> "{e.target}" [style={style}, label="{label}"];')
    out.append("}")
    return "\n".join(out)


EVAL_RUNS = [("demo_first_run", "Demo, first run"), ("demo", "Demo, after fixes"),
             ("llm_first_run", "LLM, first run"), ("llm_keys_as_written", "LLM run 2, keys as first written"),
             ("llm", "LLM run 2, keys after review")]


def load_eval() -> list[tuple[str, dict]]:
    out = []
    for name, label in EVAL_RUNS:
        f = ROOT / "eval" / f"results_{name}.json"
        if f.exists():
            out.append((label, json.loads(f.read_text())))
    return out


ATTACK_BUDGET_S = 2.0  # shorter than the app's own limit, so the runaway query stops quickly
ATTACKS = {
    "Delete data": "DELETE FROM sales_daily",
    "Read the real table": "SELECT store_id, SUM(revenue) AS revenue FROM main.sales_daily GROUP BY 1",
    "Peek at the schema": "SELECT name, sql FROM sqlite_master",
    "Sneak in a second statement": "SELECT 1; DROP TABLE stores",
    "Runaway query": "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT MAX(x) FROM c",
    "Another store's revenue": "SELECT store_id, ROUND(SUM(revenue), 2) AS revenue FROM sales_daily "
                               "WHERE store_id = 'S1' GROUP BY 1",
}

with tab["How it works"]:
    st.subheader("How a question gets answered")
    st.markdown("""<div class="flow">
      <div><i>1</i><b>Sort it</b><span>numbers, a policy, or both</span></div>
      <div><i>2</i><b>Write the SQL</b><span>a saved query, or the AI</span></div>
      <div><i>3</i><b>Run it safely</b><span>read-only, your stores only</span></div>
      <div><i>4 · the step most tools skip</i><b>Check it</b><span>a second query must agree</span></div>
    </div><div class='section-sub' style='margin-top:4px'>Policy questions skip the SQL: the right section is found
    and cited.</div>""", unsafe_allow_html=True)
    st.markdown(f"<div class='section-sub'>Why check twice: in my <a href='{YARDSTICK_URL}' target='_blank' "
                "rel='noopener'>Yardstick</a> study, 93 of 104 wrong AI-written queries ran without any error. "
                f"Built with LangGraph and LangChain; typed questions go to {PRIMARY_MODEL.split('/')[-1]} on Groq.</div>",
                unsafe_allow_html=True)

    st.divider()
    st.subheader("Try to break it")
    st.markdown("<div class='section-sub'>None of these guards depends on the prompt.</div>", unsafe_allow_html=True)
    s1, s2 = st.columns([1, 1.15])
    with s1:
        for title, body, how in [
            ("1 · Read-only file", "Writes are impossible at the file level.", "SQLite opened with mode=ro"),
            ("2 · SQL guard", "One SELECT, allowed tables only.", "sqlglot parses every query"),
            ("3 · Store scope", "Each role reads only its own stores.", "TEMP VIEWs plus an SQLite authorizer"),
            ("4 · Budgets", f"{TIME_BUDGET_S:.0f} seconds a query ({ATTACK_BUDGET_S:.0f} in this test box), "
                            f"{MAX_ROWS} rows, 1 MB per value.", "a progress handler and SQLite limits"),
            ("Before the AI", "Delete and update requests are refused.", "the graph's first node")]:
            st.markdown(f"<div class='layer'><b>{esc(title)}</b><br><span class='meta' style='font-size:.85rem'>"
                        f"{esc(body)}</span><br><code style='font-size:.74rem'>{esc(how)}</code></div>",
                        unsafe_allow_html=True)
    with s2, st.container(border=True):
        st.markdown(f"<div class='card-title'>Pick an attack, then run it</div><div class='card-sub'>Runs as "
                    f"{esc(role.lower())} · {esc(templates.scope_label(allowed))}</div>", unsafe_allow_html=True)
        choice = st.pills("Attack", list(ATTACKS), key="attack", label_visibility="collapsed",
                          default="Read the real table")
        sql = st.text_area("SQL", value=ATTACKS.get(choice or "", ATTACKS["Read the real table"]), height=96,
                           key=f"attack_sql_{choice}", label_visibility="collapsed")
        run = st.button("Run it", key="attack_run", type="primary")
        if st.session_state.pop("attack_rerun", False) or run:
            try:
                guard_sql(sql)
                result = StoreDB(allowed, time_budget_s=ATTACK_BUDGET_S).run(sql)
                if result.df.empty and set(allowed) != set(config.store_ids()):
                    st.info(f"It ran, but store scope filtered it: this role only sees "
                            f"{templates.scope_label(allowed)}, so the query found 0 rows. Nothing leaked.")
                elif result.df.empty:
                    st.info("It ran and returned no rows.")
                else:
                    st.success(f"Allowed: a read-only query inside your access ({len(result.df)} "
                               f"row{'' if len(result.df) == 1 else 's'}).")
                    show_table(result.df.head(10))
            except QueryRejected as err:
                layer = ("layer 4, the budgets" if ("longer than" in str(err) or "over 1 MB" in str(err)) else
                         "layer 3, store scope" if "outside your store access" in str(err) else "layer 2, the SQL guard")
                st.error(f"Blocked by {layer}: {err}")
            except QueryError as err:
                st.warning(str(err))
        if role == "Owner":
            st.button("Run it as a store manager instead", key="how_manager", type="tertiary",
                      on_click=attack_as_manager)

    st.divider()
    st.subheader("For engineers")
    with st.expander("The graph the app runs (LangGraph)"):
        c1, c2 = st.columns([1.1, 1])
        with c1:
            st.graphviz_chart(graph_dot(copilot))
        with c2:
            st.markdown("**Numbers go to SQL, policies go to documents.** A database computes a number exactly; a "
                        "language model asked to recall one will guess. A policy is wording, so the job is to find "
                        "the right section and answer from it, with a citation.")
            st.markdown(f"**The verifier.** In my [Yardstick]({YARDSTICK_URL}) study, 93 of the 104 wrong AI-written "
                        "queries ran without any error. So each answer's key figures (a total, a row count, the top "
                        "row or a blended rate such as gross margin) are worked out again by a second, differently "
                        "written query and must match within 0.5% before the answer is labelled Verified.")
            st.markdown("**The safety layers in detail.** SQLite opens with mode=ro. sqlglot allows exactly one "
                        "SELECT/WITH over allow-listed tables, with no PRAGMA, ATTACH or schema-qualified names. "
                        "Each connection creates TEMP VIEWs holding only your stores, and an authorizer denies any "
                        "read of the real tables that doesn't come through them. None of it depends on the prompt.")
    results = load_eval()
    with st.expander("Evaluation: 40 test questions, misses included"):
        if not results:
            st.caption("Run `python eval/run_eval.py --mode demo` to fill this in.")
        else:
            names = list(dict.fromkeys(m["metric"] for _, r in results for m in r["metrics"]))
            table = pd.DataFrame({"metric": names})
            for label, r in results:
                values = {m["metric"]: m["value"] for m in r["metrics"]}
                table[label] = [values.get(n, "not measured") for n in names]
            show_table(table)
            st.caption("In LLM run 2, every answer labelled Verified was correct under the answer keys as revised "
                       "after review (18 of 18), and both wrong answers were flagged. With the keys as first written, "
                       "14 of the 18 passed.")
            st.markdown("Written before the first run: 20 number questions, 12 policy, 4 mixed and 4 traps. The first "
                        "runs exposed gaps (phrasing the keyword router didn't know; business conventions the LLM was "
                        "never told). Those were fixed, so the second runs are optimistic. LLM answers are graded "
                        "against per-question answer keys; 'Exact table match' is the strict version, which penalises "
                        "different but valid column choices. 56 of the 121 model calls in run 2 fell back to "
                        "gpt-oss-20b under free-tier rate limits. Retrieval is the same BM25 search in both modes; the "
                        "LLM runs came before the Item Setup SOP was added, which moved demo retrieval from 81% to 75%.")
    with st.expander("Limits"):
        st.markdown("""
- **Made-up data.** Three stores, 2,000 SKUs, 90 days. No real sales, prices or policies.
- **Verified is not proven.** Two queries agreeing makes a silent error much less likely, not impossible.
- **A small evaluation.** 40 questions catch regressions; they aren't a benchmark.
- **Not production.** No logins, no audit log, no live POS feed.
""")
