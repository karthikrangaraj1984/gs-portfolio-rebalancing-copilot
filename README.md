# Portfolio Rebalancing Copilot

A working demo of an AI copilot for wealth advisors. A deterministic engine finds client households that have drifted from their target asset allocation and proposes trades to bring them back **at the lowest tax cost**: it trades inside IRAs first, harvests losses without wash sales, waits for short-term lots that are about to turn long-term, stays within a client's annual gains budget and never touches restricted stock. Claude reviews the plan the way a careful advisor would, compares alternatives, explains the tax impact in plain words and prepares a proposal. **An advisor approves it.** Claude can save and submit a proposal, but it has no way to approve one or place an order.

> **All data is synthetic.** Every client, account, fund, ticker and price was invented for this demo. Any resemblance to a real one is coincidental. This is not investment or tax advice, and the tax rules are simplified (see *Limits* below).

| Front end | Use |
|---|---|
| **Streamlit web app** (`app.py`) | Book, Household (drift chart, the engine's plan, tax lots), *Ask the copilot* chat, Approvals (the human step) and Audit trail |
| **Claude agent** (`python -m rebal.agent`) | A command-line copilot that reviews households and prepares proposals |
| **MCP server** (`python -m rebal.server`) | The same tools in Claude Desktop or Claude Code. Proposals it saves appear on the web app's Approvals page |
| **CLI** (`python -m rebal.cli`) | The engine and the approval workflow without Claude |

## Demo video

[**Watch the 4½-minute demo**](docs/demo.mp4) ([subtitles](docs/demo.srt)). It covers the workflow, the engine's rules, four households, a live Claude chat on a tax-loss harvest with wash-sale traps, and the approval step with client consent and a supervising principal.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.png">
  <img alt="Architecture: synthetic client book, tax-aware engine, shared tool layer, front ends (Claude agent, Streamlit app, MCP server), proposals and audit trail, and the named advisor who approves" src="docs/architecture.png">
</picture>

## Why an agent, and not just an optimizer

The arithmetic of rebalancing is easy; the judgment around it is not. Is the drift big enough to act on? Is it worth paying short-term tax now or waiting three weeks? Will a dividend reinvestment or a spouse's monthly Roth purchase wash the loss we are about to harvest? Can the trade be done in the IRA instead? How do you explain all of that to a client in four sentences?

The split in this demo is deliberate: **every number comes from the engine** (trades, lots, gains, tax, wash sales, drift), and Claude never computes tax itself. Claude decides which questions to ask, runs the engine with different options, compares the results, catches what the engine missed, and writes the rationale and the client summary. In testing, Claude improved on the engine's plan for the Morenos by also switching the Roth's emerging-markets fund, which removed a wash sale the engine had only flagged.

## The demo book

Eight households, $12.5m, priced at the 15 Dec 2026 close and reviewed on 16 Dec 2026, two weeks before the end of the tax year. Rebuild the data with `python -m rebal.generate`.

| Household | Model | What it shows | What the engine proposes |
|---|---|---|---|
| H-101 Hartley | Balanced | US stocks rallied: large cap +9 points, bonds −8 | **Asset location.** The whole rebalance happens in Tom's IRA. Estimated tax: $0 |
| H-102 Moreno | Growth | Losses in emerging markets and international funds; dividends reinvest into EMKX and Ana's Roth buys EMKX every month | **Tax-loss harvest swaps** into funds on different indexes (EMKB, IDVA), selling the reinvested-dividend lot in the same trade. It flags the $183 washed for good by the Roth's 1 Dec purchase, and the 1 Jan purchase to pause. Estimated tax: −$2,380 |
| H-103 Chen | Conservative | Every class inside its band | **No trades.** Doing nothing is a valid answer |
| H-104 Brooks | Aggressive | $250,000 bonus deposited on 14 Dec | **Invest new cash** into the underweight classes, no sales |
| H-105 Whitaker | Growth | 32% in Kovara stock with a $22 basis, a $150,000 annual gains budget ($60,000 used), non-discretionary | **Gains budget and concentration.** Sells the highest-basis KVRA lot up to the budget and rebalances the rest in the IRA. Needs the client's consent and a supervising principal |
| H-106 Okafor | Balanced | $48,000 of the 2026 RMD due on 22 Dec | **Raise cash** in the IRA for the withdrawal while rebalancing |
| H-107 Lindqvist | Growth | Director of Beltane Therapeutics (trading window closed); harvested IDVX two weeks ago | **Restricted stock** is never traded; buys IDVA rather than IDVX to avoid washing the earlier loss, and munis in the 35% bracket |
| H-108 Reyes | Aggressive | Small cap +5.5 points, but every lot was bought on 5 Jan 2026 | **Wait.** The lots turn long-term on 6 Jan 2027; waiting 21 days saves about $2,296. With *defer* off, the engine shows the trim now and its $4,455 tax |

## How the engine decides

1. **Trigger.** Rebalance only when an asset class is outside its tolerance band (the 5/25 rule: the smaller of 5 points or 25% of the target, at least 1 point) or cash is needed for a withdrawal.
2. **Cash for withdrawals** scheduled in the next 30 days is set aside first.
3. **Harvest swaps** in taxable accounts: a lot with a loss of $2,500 and 5% or more is sold, and the proceeds go into a fund on a different index in the same asset class.
4. **Rebalance in IRAs and Roths first**, then in taxable accounts, selling losses first, then the concentrated stock if the IPS asks to reduce it, then long-term gains with the highest cost basis, then short-term gains. Short-term lots that turn long-term within 30 days are held back. Sales stop at the household's annual gains budget. Restricted securities are never traded.
5. **Buys** use the primary fund for the class, municipal bonds in taxable accounts for the 32% bracket and up, and the replacement fund when the primary's index was sold at a loss in the plan or in the last 30 days.
6. **Checks** on the final list: wash sales across every household account and scheduled purchases, realized gains netted against gains already realized this year, the change in this year's tax, drift after the trades, and which approvals are needed. `evaluate_trades` runs the same checks on any list of trades.

## Controls on the approval step

| Control | Where it is enforced |
|---|---|
| The copilot has no approve or order tool, and `record_decision` refuses the copilot's identity | `rebal/tools.py`, `rebal/proposals.py` |
| Every decision needs a named reviewer and a written rationale | `rebal/proposals.py` |
| A non-discretionary account needs the client's consent recorded with the approval | `rebal/proposals.py` |
| A **supervising principal** must also approve when estimated tax is over $25,000 or a concentrated stock (over 10% of the household) is sold, and it must be a different person | `rebal/proposals.py` |
| Restricted securities can't be in a proposal; invalid trades (overdrawn accounts, shares not held) are refused | `rebal/engine.py` |
| A new proposal supersedes any open one for the same household; every step goes to the audit trail | `rebal/proposals.py` |
| Approval only stages an order list for the trading desk. Nothing is sent to a market | `rebal/proposals.py` |

## Quick start (Windows)

```powershell
.\setup.ps1        # venv, packages, empty proposals database
.\run_app.bat      # opens http://localhost:8501
.\run_agent.bat    # optional: chat with the copilot in the terminal
.\reset_demo.bat   # optional: delete all proposals to start the demo again
```

macOS or Linux:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m rebal.cli init
python -m streamlit run app.py
```

The chat needs Anthropic credentials: run `ant auth login`, or put `ANTHROPIC_API_KEY=sk-ant-...` in a `.env` file in this folder. Everything except the chat works without a key. The agent uses `claude-opus-5-5` with adaptive thinking at medium effort (override with `REBAL_AGENT_MODEL` and `REBAL_AGENT_EFFORT`).

## A five-minute demo

1. **Book.** Seven of eight households are outside their bands. Point out the flags: harvestable losses, withdrawal due, concentrated stock, restricted security, non-discretionary.
2. **Household → H-101.** The chart shows large cap far right of its band; the plan does everything in the IRA, so the tax tile reads $0.
3. **Household → H-108.** No trades, with a note: waiting 21 days saves about $2,296. Turn off *Wait for short-term lots* to see the trim now and its tax.
4. **Ask the copilot:** *"The Morenos (H-102) have losses in emerging markets. Harvest them without a wash sale and prepare a proposal."* Open *Show working* to see it check the Roth's purchases, run the engine, test a better version with `evaluate_trades` and save the proposal.
5. **Approvals.** Approve the proposal as Marcus Bell. Then save the H-105 plan and show that it needs the client's consent and Elena Ruiz as supervising principal; Marcus can't give the second approval.
6. **Audit trail.** Every step, who took it, and the staged orders.

## Command line

```bash
python -m rebal.cli households
python -m rebal.cli propose H-102
python -m rebal.cli propose H-108 --no-defer
python -m rebal.cli save H-101 --submit
python -m rebal.cli decide PRP-H101-1 approve --reviewer "Dana Whitfield" --rationale "Fixes drift at no tax"
python -m rebal.agent -v -q "Which households need rebalancing today?"
```

## Claude Desktop

Copy `claude_desktop_config.example.json` into Claude Desktop's config, fix the paths, and restart. The tools are `list_households`, `get_household`, `get_holdings`, `get_drift`, `get_transactions`, `list_securities`, `check_wash_sale`, `propose_rebalance`, `evaluate_trades`, `save_proposal`, `submit_for_approval`, `get_proposal` and `list_proposals`.

## Tests

```bash
python -m pytest -q
```

32 tests: one per household scenario, trade validation and wash sales, the approval controls, every agent tool, the agent loop with a scripted Claude, the MCP server, and every page of the web app.

## Limits

- **Tax is simplified.** Federal and state rates are flat marginal rates; NIIT is applied as a flat 3.8%; no AMT, phase-outs or state-specific rules. A net loss offsets up to $3,000 of ordinary income.
- **Wash sales are simplified.** Funds on the same index count as substantially identical (a firm policy choice; the IRS has not ruled on it). A loss is disallowed share for share against purchases in the 61-day window, in any household account, that are still held after the plan, plus scheduled automatic purchases. Shares bought in the window and sold in the same plan are not counted as replacements; practice differs on this, especially for IRA purchases, so a tax adviser should confirm.
- **No market impact, bid-ask spreads, fractional shares, mutual fund settlement or trading costs.** Prices are one snapshot.
- **One household view.** Accounts held elsewhere (a 401(k), a spouse's outside account) aren't visible, and Claude says so.

## Project layout

```
rebal/generate.py    synthetic book -> data/seed/*.csv
rebal/data.py        loaders
rebal/portfolio.py   a household's lots, cash, drift and bands
rebal/engine.py      the tax-aware planner and evaluate() checks
rebal/proposals.py   proposals, approval workflow, audit trail (SQLite)
rebal/tools.py       the tool surface shared by the agent, MCP server and app
rebal/agent.py       Claude agent loop (Messages API, manual tool loop)
rebal/server.py      MCP server
rebal/cli.py         command line
app.py               Streamlit app
docs/                architecture diagram and demo video
```
