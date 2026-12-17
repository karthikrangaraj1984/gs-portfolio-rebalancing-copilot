"""Portfolio Rebalancing Copilot — web app.

    python -m streamlit run app.py

Five pages: Book (every household's drift and flags), Household (drift chart, the engine's tax-aware plan, tax
lots), Ask the copilot (Claude chat with the same tools as the MCP server), Approvals (the advisor's step) and
Audit trail. All clients and securities are synthetic."""
from __future__ import annotations

import html

import altair as alt
import pandas as pd
import streamlit as st

from rebal import config, proposals
from rebal.agent import DEFAULT_MODEL, RebalTools, make_client, stream_turn
from rebal.engine import propose
from rebal.proposals import STATUS_LABEL
from rebal.tools import get_holdings, get_household, list_households

MAX_QUESTIONS = 30
PAGES = ["Book", "Household", "Ask the copilot", "Approvals", "Audit trail"]
SUGGESTIONS = [
    "Which households need rebalancing today, and why?",
    "Rebalance the Hartley household (H-101). Can we do it without paying tax?",
    "The Morenos (H-102) have losses in emerging markets. Harvest them without a wash sale and prepare a proposal.",
    "Should we trim Maya Reyes's small-cap position (H-108) now or wait? Compare both.",
    "Helen Whitaker (H-105) wants to keep reducing Kovara stock. How far can we go this year?",
]

st.set_page_config(page_title="Portfolio Rebalancing Copilot", page_icon="⚖️", layout="wide",
                   initial_sidebar_state="collapsed")

FG, MUTED, LINE, PANEL = "#141413", "#6F6D66", "#E6E3DA", "#FFFFFF"
BEFORE, AFTER, BAND = "#f47230", "#257de0", "#E6E3DA"    # categorical slots 2 and 1; band in a neutral
STATUS_STYLE = {"approved": ("#E4EFE1", "#2F5D2B"), "rejected": ("#F6DDD3", "#8A3418"),
                "pending_approval": ("#F6ECD5", "#7A5A12"), "pending_principal": ("#F6ECD5", "#7A5A12")}

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Source+Serif+4:opsz,wght@8..60,400&display=swap');
html, body, .stMarkdown, .stDataFrame, button, input, textarea {{ font-family: Inter, system-ui, -apple-system, "Segoe UI", sans-serif; }}
.block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1180px; }}
header[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stSidebar"], [data-testid="collapsedControl"], [data-testid="stSidebarCollapsedControl"] {{ display: none; }}
.k-title {{ font-family: "Source Serif 4", Georgia, serif; font-weight: 400; font-size: 2.1rem; line-height: 1.15;
           color: {FG}; margin: .6rem 0 .35rem; text-wrap: balance; }}
.k-take {{ font-size: 1.02rem; line-height: 1.6; color: {FG}; max-width: 80ch; margin: 0; }}
.k-take b {{ font-weight: 600; font-variant-numeric: tabular-nums; }}
.k-meta {{ color: {MUTED}; font-size: .8rem; line-height: 1.5; margin: .45rem 0 0; max-width: 95ch; }}
.k-tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin: 1.3rem 0 .6rem; }}
.k-tile {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; padding: 14px 16px;
          display: flex; flex-direction: column; gap: 4px; min-width: 0; }}
.k-tile .lab, .k-tile .sub {{ color: {MUTED}; font-size: .78rem; line-height: 1.4; }}
.k-tile .num {{ font-family: "Source Serif 4", Georgia, serif; font-size: 1.7rem; line-height: 1.1;
               font-variant-numeric: tabular-nums; color: {FG}; }}
.k-h2 {{ font-size: 1.05rem; font-weight: 600; color: {FG}; margin: 1.4rem 0 .15rem; }}
.k-note {{ color: {MUTED}; font-size: .8rem; line-height: 1.5; margin: 0 0 .5rem; max-width: 88ch; }}
.k-banner {{ background: #F0EEE6; border-radius: 8px; padding: 8px 12px; font-size: .8rem; color: {MUTED}; margin: 0 0 .4rem; }}
.k-legend {{ display: flex; gap: 16px; font-size: .8rem; color: {MUTED}; margin: .2rem 0 .3rem; flex-wrap: wrap; }}
.k-legend span i {{ display: inline-block; width: 10px; height: 10px; border-radius: 5px; margin-right: 5px; vertical-align: -1px; }}
.k-list {{ margin: .2rem 0 .6rem 1.1rem; padding: 0; font-size: .9rem; line-height: 1.55; color: {FG}; max-width: 95ch; }}
div[data-testid="stExpander"] details {{ border: 1px solid {LINE}; border-radius: 10px; background: {PANEL}; }}
</style>""", unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x))


def md_safe(text: str) -> str:
    """Streamlit treats text between two $ signs as LaTeX; escape them."""
    return text.replace("\\$", "$").replace("$", "\\$")


def money(x, signed=False) -> str:
    if x is None:
        return ""
    s = f"${abs(x):,.0f}"
    return ("-" + s if x < 0 else ("+" + s if signed and x > 0 else s))


def title(text: str, take: str | None = None, meta: str | None = None):
    st.markdown(f'<div class="k-title">{esc(text)}</div>'
                + (f'<p class="k-take">{take}</p>' if take else "")
                + (f'<p class="k-meta">{meta}</p>' if meta else ""), unsafe_allow_html=True)


def tiles(items: list[tuple]):
    cells = "".join(f'<div class="k-tile"><span class="lab">{esc(a)}</span><span class="num">{esc(b)}</span>'
                    f'<span class="sub">{esc(c)}</span></div>' for a, b, c in items)
    st.markdown(f'<div class="k-tiles">{cells}</div>', unsafe_allow_html=True)


def section(heading: str, note: str | None = None):
    st.markdown(f'<div class="k-h2">{esc(heading)}</div>'
                + (f'<p class="k-note">{esc(note)}</p>' if note else ""), unsafe_allow_html=True)


def bullets(items: list[str]):
    if items:
        st.markdown('<ul class="k-list">' + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>",
                    unsafe_allow_html=True)


SYNTH = (f"All clients, accounts and funds are synthetic, invented for this demo. Prices as of the "
         f"{config.PRICE_DATE:%d %b %Y} close; review date {config.AS_OF:%a %d %b %Y}. Tax figures are estimates, "
         f"not tax advice.")


def conn():
    if "conn" not in st.session_state:
        st.session_state.conn = proposals.connect()
    return st.session_state.conn


def drift_chart(plan: dict):
    """Each asset class: the tolerance band around the target, the weight before (orange) and after (blue)."""
    rows = []
    for b, a in zip(plan["drift_before"], plan["drift_after"]):
        rows.append({"Class": b["label"], "Target": b["target_pct"], "Low": b["target_pct"] - b["band_pp"],
                     "High": b["target_pct"] + b["band_pp"], "Before": b["weight_pct"], "After": a["weight_pct"],
                     "Drift before": b["drift_pp"], "Drift after": a["drift_pp"]})
    df = pd.DataFrame(rows)
    order = list(df["Class"])
    y = alt.Y("Class:N", sort=order, title=None, axis=alt.Axis(labelLimit=200))
    tip = [alt.Tooltip("Class:N"), alt.Tooltip("Target:Q", format=".0f", title="Target %"),
           alt.Tooltip("Before:Q", format=".1f", title="Before %"), alt.Tooltip("After:Q", format=".1f", title="After %"),
           alt.Tooltip("Low:Q", format=".1f", title="Band low %"), alt.Tooltip("High:Q", format=".1f", title="Band high %")]
    band = alt.Chart(df).mark_bar(color=BAND, height=14, cornerRadius=4).encode(
        y=y, x=alt.X("Low:Q", title="Weight of household (%)"), x2="High:Q", tooltip=tip)
    target = alt.Chart(df).mark_tick(color=MUTED, thickness=2, size=20).encode(y=y, x="Target:Q", tooltip=tip)
    before = alt.Chart(df).mark_point(color=BEFORE, size=110, filled=False, strokeWidth=2.5).encode(
        y=y, x="Before:Q", tooltip=tip)
    after = alt.Chart(df).mark_point(color=AFTER, size=110, filled=True, stroke="white", strokeWidth=2).encode(
        y=y, x="After:Q", tooltip=tip)
    chart = (band + target + before + after).properties(height=44 * len(df))
    st.markdown(f'<div class="k-legend"><span><i style="background:{BAND}"></i>Tolerance band</span>'
                f'<span><i style="background:{MUTED};border-radius:1px;width:3px"></i>Target</span>'
                f'<span><i style="background:transparent;border:2px solid {BEFORE}"></i>Now</span>'
                f'<span><i style="background:{AFTER}"></i>After the plan</span></div>', unsafe_allow_html=True)
    st.altair_chart(chart.configure(font="Inter").configure_view(strokeWidth=0)
                    .configure_axis(labelColor=MUTED, titleColor=MUTED, labelFontSize=11, gridColor="#EFEDE6",
                                    domainColor=LINE, tickColor=LINE), use_container_width=True)


def trades_frame(plan: dict) -> pd.DataFrame:
    return pd.DataFrame([{"Account": f"{t['account_id']} ({t['account_type']})", "Action": t["action"].title(),
                          "Fund": t["ticker"], "Name": t["name"], "Shares": t["shares"], "Amount": t["amount"],
                          "Realized gain": t.get("realized_gain"), "Why": t["reason"]} for t in plan["trades"]])


MONEY_COLS = {"Amount": st.column_config.NumberColumn(format="$%,.0f"),
              "Realized gain": st.column_config.NumberColumn(format="$%,.0f"),
              "Value": st.column_config.NumberColumn(format="$%,.0f"),
              "Harvestable losses": st.column_config.NumberColumn(format="$%,.0f")}

# ---------------------------------------------------------------------------- page switch

st.session_state.setdefault("page", PAGES[0])
if hasattr(st, "segmented_control"):
    st.segmented_control("Page", PAGES, key="page", label_visibility="collapsed")
else:
    st.radio("Page", PAGES, key="page", horizontal=True, label_visibility="collapsed")
page = st.session_state.page or st.session_state.get("last_page", PAGES[0])
st.session_state.last_page = page

# ---------------------------------------------------------------------------- Book

if page == "Book":
    book = list_households(conn=conn())["households"]
    out = [h for h in book if h["breaches"]]
    waiting = sum(h["proposal_status"] in ("pending_approval", "pending_principal") for h in book)
    aum = sum(h["value"] for h in book)
    take = (f"<b>{len(out)}</b> of <b>{len(book)}</b> client households have drifted outside their tolerance bands. "
            f"The copilot proposes trades that bring them back to target at the lowest tax cost: trade in IRAs first, "
            f"harvest losses without wash sales, wait for short-term lots about to turn long-term, and respect gains "
            f"budgets and restricted stock. <b>An advisor approves every proposal.</b>")
    title("Portfolio Rebalancing Copilot", take, SYNTH)
    tiles([("Households", f"{len(book)}", f"${aum / 1e6:,.1f}m under advice"),
           ("Outside their bands", f"{len(out)}", "5/25 tolerance rule"),
           ("Harvestable losses", money(sum(h["harvestable_losses"] for h in book)), "In taxable accounts"),
           ("Awaiting approval", f"{waiting}", "Proposals in the queue"),
           ("Approved", f"{sum(h['proposal_status'] == 'approved' for h in book)}", "Orders staged (simulated)")])
    section("The book", "Worst drift is the asset class furthest from its target, in percentage points. Open the "
                        "Household page for the plan, or ask the copilot.")
    st.dataframe(pd.DataFrame([{"Household": h["household_id"], "Name": h["name"],
                                "Model": h["model"], "Value": h["value"],
                                "Worst drift (pp)": h["max_drift_pp"],
                                "Outside band": ", ".join(h["breaches"]) or "none",
                                "Harvestable losses": h["harvestable_losses"], "Flags": ", ".join(h["flags"]),
                                "Proposal": STATUS_LABEL.get(h["proposal_status"], "none") if h["proposal_id"] else "none"}
                               for h in book]),
                 hide_index=True, width="stretch", height=36 * (len(book) + 1) + 3,
                 column_config={**MONEY_COLS, "Worst drift (pp)": st.column_config.NumberColumn(format="%+.1f"),
                                "Flags": st.column_config.TextColumn(width="large")})
    section("How the engine decides")
    bullets(["Rebalance only when an asset class is outside its band (the smaller of 5 points or 25% of target), "
             "or cash is needed for a withdrawal. Inside the bands, doing nothing is the answer.",
             "Trade in IRAs and Roth IRAs first: no tax there (asset location).",
             "In taxable accounts sell losses first, then long-term gains with the highest cost basis, then short-term gains.",
             "Harvest losses of $2,500 and 5% or more by swapping into a fund on a different index, and check every "
             "account, IRAs included, plus scheduled purchases, for wash sales.",
             "Hold back short-term lots that turn long-term within 30 days, and report the saving.",
             "Never trade a restricted security; stop at the household's annual gains budget.",
             "Claude explains and prepares the proposal. A named advisor approves it, and a supervising principal "
             "too when estimated tax is over $25,000 or a concentrated stock is sold."])

# ---------------------------------------------------------------------------- Household

elif page == "Household":
    book = list_households(conn=conn())["households"]
    ids = [h["household_id"] for h in book]
    st.session_state.setdefault("hh", ids[0])
    hid = st.selectbox("Household", ids, key="hh",
                       format_func=lambda i: next(f"{h['household_id']} · {h['name']} · {h['model']} · "
                                                  f"{', '.join(h['flags']) or 'in balance'}" for h in book if h["household_id"] == i))
    info = get_household(hid)
    c1, c2, c3 = st.columns(3)
    harvest = c1.toggle("Harvest losses", value=True, key=f"harv_{hid}")
    defer = c2.toggle("Wait for short-term lots turning long-term", value=True, key=f"defer_{hid}")
    force = c3.toggle("Rebalance even inside the bands", value=False, key=f"force_{hid}")
    plan = propose(hid, harvest=harvest, defer_short_term=defer, force=force)
    t = plan["tax"]
    take = (f"{esc(info['members'])}. {esc(info['notes'])}")
    title(f"{info['name']} · {info['model']}", take,
          f"Advisor {esc(info['advisor'])} · {'discretionary' if info['discretionary'] else 'non-discretionary: client consent needed'} · "
          f"tax rates {t['rates']['short_term_pct']}% short-term, {t['rates']['long_term_pct']}% long-term"
          + (f" · <b>restricted:</b> {esc(info['restriction_note'])}" if info["restricted"] else "") + " · " + SYNTH)
    tiles([("Household value", money(plan["household_value"]), f"{len(info['accounts'])} accounts"),
           ("Worst drift", f"{plan['max_drift_before_pp']:+.1f} pp", "now"),
           ("After the plan", f"{plan['max_drift_after_pp']:+.1f} pp", f"{plan['trade_count']} trades"),
           ("Estimated tax", money(t["estimated_tax"]), "change in this year's tax"),
           ("Losses harvested", money(t["losses_harvested"]),
            f"{money(t['wash_sale_disallowed'])} washed" if t["wash_sale_disallowed"] else "no wash sales")])
    section("Allocation against target")
    drift_chart(plan)
    section("The engine's plan", "Every trade, lot and tax figure below comes from the deterministic engine. Claude "
                                 "explains and challenges it on the next page; an advisor approves it.")
    if plan["trades"]:
        st.dataframe(trades_frame(plan), hide_index=True, width="stretch", column_config=MONEY_COLS)
    else:
        st.info("No trades proposed.")
    bullets(plan["engine"]["notes"])
    if plan["warnings"]:
        section("Checks")
        bullets(plan["warnings"])
    ap = plan["approvals"]
    need = ["advisor"] + (["supervising principal"] if ap["supervising_principal"] else []) + \
           (["client consent"] if ap["client_consent"] else [])
    st.caption("Approval needed: " + ", ".join(need) + (f" ({'; '.join(ap['principal_reasons'])})" if ap["principal_reasons"] else ""))
    if plan["trades"] and st.button("Save and submit this plan for approval", type="primary"):
        out = proposals.save_proposal(hid, plan["engine"]["proposed_trades"],
                                      "Engine plan saved from the Household page without a Claude review.",
                                      created_by="advisor (web app)", conn=conn())
        proposals.submit_for_approval(out["proposal_id"], actor="advisor (web app)", conn=conn())
        st.success(f"{out['proposal_id']} is waiting on the Approvals page.")
    with st.expander("Accounts and tax lots"):
        st.dataframe(pd.DataFrame(info["accounts"]), hide_index=True, width="stretch")
        lots = pd.DataFrame(get_holdings(hid)["lots"])
        st.dataframe(lots[["lot_id", "account_id", "ticker", "shares", "cost_per_share", "acquired", "market_value",
                           "unrealized_gain", "unrealized_pct", "term", "long_term_on"]],
                     hide_index=True, width="stretch")
        if info["scheduled_cash_flows"]:
            st.markdown("**Scheduled**")
            st.dataframe(pd.DataFrame(info["scheduled_cash_flows"]), hide_index=True, width="stretch")

# ---------------------------------------------------------------------------- Ask the copilot

elif page == "Ask the copilot":
    title("Ask the copilot", "Claude works with the same tools as the MCP server: households, drift, tax lots, "
                             "transactions, wash-sale checks and the rebalancing engine. It can save and submit a "
                             "proposal but cannot approve one or place an order.",
          "Open <i>Show working</i> under an answer to see every tool call. " + SYNTH)
    try:
        client = make_client()
    except Exception as exc:  # no SDK or no credentials
        st.warning("Chat needs Anthropic credentials. Run `ant auth login`, or put `ANTHROPIC_API_KEY=sk-ant-...` in a "
                   f"`.env` file in this folder, then refresh this page. ({type(exc).__name__})")
        st.stop()

    st.session_state.setdefault("api_messages", [])
    st.session_state.setdefault("transcript", [])

    def render_tool(call: dict):
        r = call["result"]
        args = ", ".join(f"{k}={v!r}" for k, v in call["input"].items()
                         if k not in ("trades", "rationale", "client_summary", "open_items"))
        st.markdown(f"`{call['name']}({args})`")
        if isinstance(r, dict) and "error" in r:
            st.caption(f"Returned an error: {r['error']}")
            return
        st.json(r, expanded=False)

    for msg in st.session_state.transcript:
        with st.chat_message(msg["role"]):
            st.markdown(md_safe(msg["text"]))
            if msg.get("tools"):
                with st.expander(f"Show working ({len(msg['tools'])} tool call{'s' if len(msg['tools']) != 1 else ''})"):
                    for call in msg["tools"]:
                        render_tool(call)

    asked = sum(1 for m in st.session_state.transcript if m["role"] == "user")
    question = st.session_state.pop("pending_question", None)
    if not st.session_state.transcript and not question:
        section("Try one of these")
        for i, s in enumerate(SUGGESTIONS):
            if st.button(s, key=f"sug{i}"):
                question = s
    typed = st.chat_input("Ask about a household…", disabled=asked >= MAX_QUESTIONS)
    question = typed or question
    if asked >= MAX_QUESTIONS:
        st.caption(f"This session has reached its {MAX_QUESTIONS}-question limit. Reload the page to start again.")

    if question:
        st.session_state.transcript.append({"role": "user", "text": question})
        with st.chat_message("user"):
            st.markdown(md_safe(question))
        st.session_state.api_messages.append({"role": "user", "content": question})
        with st.chat_message("assistant"):
            box, text, calls = st.empty(), "", []
            status = st.status("Working…", expanded=False)
            try:
                for ev in stream_turn(client, RebalTools(conn()), st.session_state.api_messages, DEFAULT_MODEL):
                    if ev["type"] == "text":
                        text += ev["text"]
                        box.markdown(md_safe(text))
                    elif ev["type"] == "tool":
                        calls.append(ev)
                        status.update(label=f"{len(calls)} tool call{'s' if len(calls) != 1 else ''}: {ev['name']}…")
                    elif ev["type"] == "stopped":
                        text += ("\n\n" if text else "") + ev["text"]
                        box.markdown(md_safe(text))
            except Exception as exc:
                text += f"\n\nThe request failed: {type(exc).__name__}: {exc}"
                box.markdown(md_safe(text))
            status.update(label=f"Done · {len(calls)} tool call{'s' if len(calls) != 1 else ''}", state="complete")
        st.session_state.transcript.append({"role": "assistant", "text": text, "tools": calls})
        st.rerun()

# ---------------------------------------------------------------------------- Approvals

elif page == "Approvals":
    pending = proposals.list_proposals("pending_approval", conn=conn()) + \
        proposals.list_proposals("pending_principal", conn=conn())
    title("Approvals", f"<b>{len(pending)}</b> proposal{'s' if len(pending) != 1 else ''} waiting. This is the "
                       "human-in-the-loop step: the copilot proposes and explains, a named advisor decides.",
          "Controls: a named reviewer and a written rationale on every decision; the copilot cannot approve; a "
          "non-discretionary account needs the client's consent recorded; a supervising principal "
          f"({', '.join(sorted(config.PRINCIPALS))}) must also approve when estimated tax is over "
          f"${config.SECOND_APPROVAL_TAX_USD:,} or a concentrated stock is sold. Approval stages orders for the "
          "trading desk; nothing is sent to a market from this demo. " + SYNTH)
    if not pending:
        st.info("Nothing to approve. Save a plan on the Household page, or ask the copilot to prepare a proposal.")
        st.stop()
    pick = st.selectbox("Proposal", [p["proposal_id"] for p in pending],
                        format_func=lambda i: next(f"{i} · {p['household_id']} · est. tax {money(p['estimated_tax'])} · "
                                                   f"{STATUS_LABEL[p['status']]}" for p in pending if p["proposal_id"] == i))
    prop = proposals.get_proposal(pick, conn=conn())
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown(f'<div class="k-banner">Prepared by {esc(prop["created_by"])} on {esc(prop["created_at"])}</div>',
                    unsafe_allow_html=True)
        with st.container(border=True, height=660):
            st.markdown(md_safe(prop["markdown"]))
    with right:
        needs = []
        if prop["needs_principal"]:
            needs.append("a supervising principal's second approval")
        if prop["needs_consent"]:
            needs.append("the client's consent")
        section("Decision", f"Status: {STATUS_LABEL[prop['status']]}." + (f" Needs {' and '.join(needs)}." if needs else ""))
        if prop["status"] == "pending_principal":
            st.info(f"{prop['first_approver']} approved. A supervising principal must confirm it, or reject it.")
        reviewer = st.text_input("Your name", key="reviewer")
        decision = st.radio("Decision", ["approve", "request_changes", "reject"],
                            format_func={"approve": "Approve", "request_changes": "Request changes", "reject": "Reject"}.get)
        consent = ""
        if prop["needs_consent"] and prop["status"] == "pending_approval":
            consent = st.text_input("Client consent (how and when the client agreed)", key=f"consent_{pick}")
        rationale = st.text_area("Rationale (required)", key=f"why_{pick}", height=100)
        if st.button("Record decision", type="primary"):
            try:
                out = proposals.record_decision(pick, decision, reviewer, rationale, consent, conn=conn())
                st.success(f"{out['proposal_id']}: {STATUS_LABEL[out['status']]} (recorded by {out['decided_by']}). "
                           + out.get("message", ""))
            except (ValueError, PermissionError, LookupError) as exc:
                st.error(str(exc))
        section("History")
        st.dataframe(pd.DataFrame(proposals.get_proposal(pick, conn=conn())["history"])[["ts", "actor", "action", "to_status", "note"]],
                     hide_index=True, width="stretch")

# ---------------------------------------------------------------------------- Audit trail

elif page == "Audit trail":
    ev = proposals.audit_trail(conn=conn())
    allp = proposals.list_proposals(conn=conn())
    title("Audit trail", f"<b>{len(ev)}</b> recorded events across <b>{len(allp)}</b> proposals, newest first. Every "
                         "draft, submission and decision is logged with who made it.", SYNTH)
    if ev:
        st.dataframe(pd.DataFrame(ev)[["ts", "proposal_id", "actor", "actor_type", "action", "from_status", "to_status", "note"]],
                     hide_index=True, width="stretch")
    if allp:
        section("All proposals")
        st.dataframe(pd.DataFrame(allp), hide_index=True, width="stretch")
    approved = [p for p in allp if p["status"] == "approved"]
    if approved:
        section("Staged orders (simulated)", "What an approval hands to the trading desk. Nothing is sent from this demo.")
        for p in approved:
            st.markdown(f"**{p['proposal_id']}**")
            st.dataframe(pd.DataFrame(proposals.get_proposal(p["proposal_id"], conn=conn())["orders"]),
                         hide_index=True, width="stretch")
