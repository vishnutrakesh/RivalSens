# RivalSens AI — three-minute demo

**Before you start:** `DEMO_MODE=true`, backend + frontend running, then **Dashboard → Reset demo** (this removes the demo companies, so the run starts from discovery). Browser on **Companies**. Optional: n8n running with the four workflows imported (see README); if not, use the offline fallback below.

| Time | Say | Do |
|---|---|---|
| 0:00–0:25 | "Indian D2C protein-bar brands list the same product on many channels. Weights, ingredients and claims drift, and the rules are moving: on 26 November the Supreme Court told FSSAI to bring in front-of-pack warnings for sugar, fat and salt. Nothing is notified yet, so it is not a violation. It is a watch item." | Open **Regulatory**. Point at the Supreme Court card: *Announced · Pending review · primary source not yet verified · Not in force.* |
| 0:25–0:45 | "Crustdata finds the brand. A person confirms it. Identification is a lead, not proof of anything." | **Companies** → *Search Crustdata*. Open a result, show *Match basis* and "Not provided" where the API gave nothing. Banner says demo data is fictional. (Live mode: same screen, real results.) |
| 0:45–1:10 | "Olostep reads the product page. We store the raw evidence, and check extraction quality before trusting it." | **Dashboard → Run monitoring.** Then **Products** → select *ProteinPeak Choco Almond*: approved 50 g vs observed 50 g, all checks passed, extraction completeness shown. |
| 1:10–1:40 | "The listing changes. Python compares it to the approved reference; no AI guesses." | **Dashboard → Advance scenario** (→ *changed*) → **Run monitoring**. **Findings**: net quantity 50 g → 45 g (*potential discrepancy*) and a new "No Added Sugar" claim (*needs human review*, not a violation). Show the exact source line. Mention the page also contained a hidden "ignore previous instructions" line — flagged, ignored. |
| 1:40–2:00 | "n8n runs this every six hours and delivers alerts." | Show the **Notification delivery** workflow in n8n (or **System** → pending events), run it, show the Telegram message. **Offline fallback:** **Dashboard → Deliver notifications** (labelled *demo dispatcher, not n8n*). |
| 2:00–2:20 | "Every observation is kept. The regulatory watchlist never turns into a current violation without a person." | **Products → Snapshot history** (baseline vs changed). **Regulatory** → *Review* shows the form that demands a primary source. |
| 2:20–2:40 | "Run it again and again: no duplicates. Break extraction: we keep the last good evidence and don't auto-resolve." | **Repeat last request** → toast says the second request was a duplicate. Then **Advance scenario** twice (*corrected*, then *failure*) and **Run monitoring**: the run is *partial*, and **Products** shows *Stale: last extraction failed* with the original timestamp. Findings stay open. See the click order below. |
| 2:40–3:00 | "₹4,999 a month is a hypothesis we have not validated. We flag potential discrepancies for human review; we never certify compliance. Today: three checks, one regulatory source, SQLite." | Back to **Dashboard**; point to health, resolved count. |

## Recommended click order (rehearsed story)
1. Reset demo → **Companies** → Search Crustdata → open *ProteinPeak Foods* → **Confirm this company** (loads its 2 fictional approved product references) → **Dashboard** → Run monitoring (baseline, 0 findings).
2. Advance → *changed* → Run monitoring (2 findings, 2 notifications queued).
3. Repeat last request (duplicate ignored) → Run monitoring again (still 2 findings).
4. Deliver notifications; on **System**, use *first attempt fails* once to show retry with backoff.
5. Advance → *corrected* → Run monitoring (both findings resolve automatically).
6. Advance → *failure* → Run monitoring (run is *partial*, evidence marked stale, nothing auto-resolved).
7. Advance → *baseline* … or set *changed* again via `POST /demo/state` to show a **reopened** finding.

## Offline fallback
Everything above works with no internet, no API keys and no n8n: the demo fixtures replace Olostep and Crustdata (labelled *fictional* everywhere), and **Deliver notifications** replaces the n8n delivery workflow (recorded as *demo dispatcher, not n8n*). If the UI itself fails, use the API docs at `http://localhost:8000/docs` (token: the `BACKEND_API_TOKEN`, default `demo-token` in demo mode).
