"""Generate the importable n8n workflow files in ./n8n.  Usage: python scripts/generate_n8n.py

The generated JSON contains NO secrets: HTTP and Telegram nodes reference credentials by NAME only
("RivalSens API token" = HTTP Header Auth with `Authorization: Bearer <BACKEND_API_TOKEN>`; "RivalSens Telegram" = Telegram API).
All endpoint URLs come from the "Config" node (edit apiBase / telegramChatId once per workflow after import).
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "n8n"
API_CRED = {"httpHeaderAuth": {"id": "", "name": "RivalSens API token"}}
TG_CRED = {"telegramApi": {"id": "", "name": "RivalSens Telegram"}}
API = "={{ $('Config').first().json.apiBase }}"


def node(name, type_, params, pos, version=1, **extra):
    return {"parameters": params, "name": name, "type": type_, "typeVersion": version, "position": pos, **extra}


def schedule(name, interval, pos=(0, 0)):
    return node(name, "n8n-nodes-base.scheduleTrigger", {"rule": {"interval": [interval]}}, list(pos), 1.2)


def config(pos):
    return node("Config", "n8n-nodes-base.set", {"assignments": {"assignments": [
        {"id": "a1", "name": "apiBase", "value": "http://localhost:8000", "type": "string"},
        {"id": "a2", "name": "telegramChatId", "value": "REPLACE_WITH_TELEGRAM_CHAT_ID", "type": "string"}]}, "options": {}},
        list(pos), 3.4, notes="Edit once after import: apiBase = where the RivalSens backend is reachable from n8n; telegramChatId = your chat.")


def http(name, method, path, pos, body=None, retry=True, on_error_output=False):
    p = {"method": method, "url": f"{API}{path}", "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
         "options": {"timeout": 120000}}
    if body is not None:
        p.update({"sendBody": True, "specifyBody": "json", "jsonBody": body})
    n = node(name, "n8n-nodes-base.httpRequest", p, list(pos), 4.2, credentials=API_CRED)
    if retry:
        n.update({"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 5000})
    if on_error_output:
        n["onError"] = "continueErrorOutput"
    return n


def code(name, js, pos):
    return node(name, "n8n-nodes-base.code", {"jsCode": js}, list(pos), 2)


def telegram(name, text_expr, pos, on_error_output=True):
    n = node(name, "n8n-nodes-base.telegram", {"chatId": "={{ $('Config').first().json.telegramChatId }}", "text": text_expr,
                                              "additionalFields": {"appendAttribution": False}}, list(pos), 1.2, credentials=TG_CRED)
    if on_error_output:
        n["onError"] = "continueErrorOutput"
    return n


def report(name, status, summary_expr, pos, run_key_expr="''"):
    body = ("={{ JSON.stringify({workflow: $workflow.name, execution_id: String($execution.id), status: '%s', run_key: %s, summary: %s}) }}"
            % (status, run_key_expr, summary_expr))
    return http(name, "POST", "/system/n8n-executions", pos, body, retry=False)


def link(src, *branches):
    return {src: {"main": [[{"node": t, "type": "main", "index": 0} for t in b] for b in branches]}}


def merge(*links):
    out = {}
    for l in links:
        out.update(l)
    return out


def workflow(name, nodes, connections, tags=("RivalSens",)):
    # Every workflow also gets a manual "Run now" trigger wired like the schedule: lets you press Execute in the
    # n8n editor during a demo, and lets `n8n execute --id` run it from the CLI (verified on n8n 2.49.9).
    sched = next(n for n in nodes if n["type"] == "n8n-nodes-base.scheduleTrigger")
    x, y = sched["position"]
    nodes = [node("Run now", "n8n-nodes-base.manualTrigger", {}, [x, y + 200], 1)] + nodes
    connections = {"Run now": connections[sched["name"]], **connections}
    return {"name": name, "nodes": nodes, "connections": connections, "active": False,
            "settings": {"executionOrder": "v1", "saveManualExecutions": True, "saveDataErrorExecution": "all", "saveDataSuccessExecution": "all"},
            "tags": [{"name": t} for t in tags], "meta": {"templateCredsSetupCompleted": False}}


# ---------------------------------------------------------------------------------------------- 1. monitoring
monitoring = workflow("RivalSens — Scheduled Monitoring", [
    schedule("Every 6 hours", {"field": "hours", "hoursInterval": 6}, (0, 0)),
    config((220, 0)),
    code("Stable run keys", """// One execution id per 6-hour window and product. If n8n re-runs this window (retry, manual re-execute,
// duplicate trigger) the SAME run_key is sent and the backend treats it as a no-op.
// A manual "Run now" is a deliberate new run, so it gets its own key per execution.
const slot = Math.floor(Date.now() / (6 * 3600 * 1000));
const manual = $('Run now').isExecuted;
return [{ json: { slot, prefix: manual ? `manual-${$execution.id}` : `sched-${slot}` } }];""", (440, 0)),
    http("Get active targets", "GET", "/monitor/targets", (660, 0)),
    code("One item per product", """const { prefix } = $('Stable run keys').first().json;
const seen = new Set();
const out = [];
for (const t of $input.first().json.targets || []) {
  if (seen.has(t.product_id)) continue;
  seen.add(t.product_id);
  out.push({ json: { product_id: t.product_id, product: t.product_name, run_key: `${prefix}-p${t.product_id}` } });
}
return out;""", (880, 0)),
    node("Iterate products", "n8n-nodes-base.splitInBatches", {"batchSize": 1, "options": {}}, [1100, 0], 3),
    http("Run monitoring (Python extracts, evaluates, stores findings)", "POST", "/monitor/run", (1320, 120),
         "={{ JSON.stringify({run_key: $json.run_key, product_ids: [$json.product_id], trigger: 'n8n'}) }}", on_error_output=True),
    report("Record result", "success",
           "`${$json.snapshots_ok} ok / ${$json.snapshots_failed} failed / ${$json.findings_opened} opened / ${$json.findings_reopened} reopened / ${$json.findings_resolved} resolved` + ($json.duplicate ? ' (duplicate request ignored)' : '')",
           (1580, 60), "$json.run_key"),
    report("Record failure", "error", "'monitor request failed after retries: ' + ($json.error ? ($json.error.message || JSON.stringify($json.error)) : 'unknown')",
           (1580, 220), "$('One item per product').item.json.run_key"),
    code("Summarise", "return [{ json: { done: true, at: new Date().toISOString() } }];", (1320, -120)),
], merge(
    link("Every 6 hours", ["Config"]), link("Config", ["Stable run keys"]), link("Stable run keys", ["Get active targets"]),
    link("Get active targets", ["One item per product"]), link("One item per product", ["Iterate products"]),
    link("Iterate products", ["Summarise"], ["Run monitoring (Python extracts, evaluates, stores findings)"]),
    link("Run monitoring (Python extracts, evaluates, stores findings)", ["Record result"], ["Record failure"]),
    link("Record result", ["Iterate products"]), link("Record failure", ["Iterate products"])))

# ---------------------------------------------------------------------------------------------- 2. notifications
notifications = workflow("RivalSens — Notification Delivery", [
    schedule("Every minute", {"field": "minutes", "minutesInterval": 1}, (0, 0)),
    config((220, 0)),
    http("Claim pending events (atomic)", "POST", "/notifications/claim", (440, 0), "={{ JSON.stringify({limit: 10, worker: 'n8n'}) }}"),
    node("Split events", "n8n-nodes-base.splitOut", {"fieldToSplitOut": "events", "options": {}}, [660, 0], 1),
    telegram("Send Telegram", "={{ $json.message }}", (880, 0)),
    http("Mark sent", "POST", "=/notifications/{{ $('Split events').item.json.id }}/ack", (1100, -60),
         "={{ JSON.stringify({claim_token: $('Split events').item.json.claim_token, outcome: 'sent', provider_message_id: String($json.result ? $json.result.message_id : '')}) }}", retry=True),
    http("Mark failed (backend schedules backoff retry)", "POST", "=/notifications/{{ $('Split events').item.json.id }}/ack", (1100, 100),
         "={{ JSON.stringify({claim_token: $('Split events').item.json.claim_token, outcome: 'failed', error: ($json.error && $json.error.message) || 'telegram send failed', retryable: true}) }}", retry=True),
], merge(link("Every minute", ["Config"]), link("Config", ["Claim pending events (atomic)"]),
         link("Claim pending events (atomic)", ["Split events"]), link("Split events", ["Send Telegram"]),
         link("Send Telegram", ["Mark sent"], ["Mark failed (backend schedules backoff retry)"])))
# URL expressions for ack nodes need the apiBase prefix
for n in notifications["nodes"]:
    if n["name"].startswith("Mark"):
        n["parameters"]["url"] = "={{ $('Config').first().json.apiBase }}/notifications/{{ $('Split events').item.json.id }}/ack"

# ---------------------------------------------------------------------------------------------- 3. regulations
regulations = workflow("RivalSens — Regulatory Monitoring", [
    schedule("Daily 06:30", {"field": "days", "daysInterval": 1, "triggerAtHour": 6, "triggerAtMinute": 30}, (0, 0)),
    config((220, 0)),
    http("Extract and compare regulatory notices (Olostep via Python)", "POST", "/regulations/check", (440, 0)),
    node("Anything new or changed?", "n8n-nodes-base.if", {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
         "conditions": [{"id": "c1", "leftValue": "={{ $json.detected }}", "rightValue": 0, "operator": {"type": "number", "operation": "gt"}}],
         "combinator": "and"}, "options": {}}, [660, 0], 2.2),
    http("Claim review notifications", "POST", "/notifications/claim", (880, -60), "={{ JSON.stringify({limit: 10, worker: 'n8n', event_types: ['regulatory_review']}) }}"),
    node("Split events", "n8n-nodes-base.splitOut", {"fieldToSplitOut": "events", "options": {}}, [1100, -60], 1),
    telegram("Send Telegram", "={{ $json.message }}", (1320, -60)),
    http("Mark sent", "POST", "/notifications/x/ack", (1540, -120),
         "={{ JSON.stringify({claim_token: $('Split events').item.json.claim_token, outcome: 'sent', provider_message_id: String($json.result ? $json.result.message_id : '')}) }}"),
    http("Mark failed", "POST", "/notifications/x/ack", (1540, 40),
         "={{ JSON.stringify({claim_token: $('Split events').item.json.claim_token, outcome: 'failed', error: ($json.error && $json.error.message) || 'telegram send failed', retryable: true}) }}"),
    report("Record execution", "success", "`detected ${$('Extract and compare regulatory notices (Olostep via Python)').item.json.detected || 0} item(s); ok=${$('Extract and compare regulatory notices (Olostep via Python)').item.json.ok}`", (880, 120)),
], merge(link("Daily 06:30", ["Config"]), link("Config", ["Extract and compare regulatory notices (Olostep via Python)"]),
         link("Extract and compare regulatory notices (Olostep via Python)", ["Anything new or changed?"]),
         link("Anything new or changed?", ["Claim review notifications"], ["Record execution"]),
         link("Claim review notifications", ["Split events"]), link("Split events", ["Send Telegram"]),
         link("Send Telegram", ["Mark sent"], ["Mark failed"]), link("Mark sent", ["Record execution"]), link("Mark failed", ["Record execution"])))
for n in regulations["nodes"]:
    if n["name"].startswith("Mark"):
        n["parameters"]["url"] = "={{ $('Config').first().json.apiBase }}/notifications/{{ $('Split events').item.json.id }}/ack"

# ---------------------------------------------------------------------------------------------- 4. weekly report
weekly = workflow("RivalSens — Weekly Report", [
    schedule("Mondays 09:00", {"field": "weeks", "weeksInterval": 1, "triggerAtDay": [1], "triggerAtHour": 9, "triggerAtMinute": 0}, (0, 0)),
    config((220, 0)),
    http("Retrieve statistics, new/resolved/unresolved findings", "GET", "/reports/weekly", (440, 0)),
    telegram("Deliver report", "={{ $json.text }}", (660, 0), on_error_output=True),
    report("Record delivery failure", "failed", "'weekly report built but Telegram delivery failed'", (880, 200)),
    report("Record execution", "success", "`report delivered: ${$('Retrieve statistics, new/resolved/unresolved findings').item.json.new_findings.length} new, ${$('Retrieve statistics, new/resolved/unresolved findings').item.json.unresolved_findings.length} unresolved`", (880, 0)),
], merge(link("Mondays 09:00", ["Config"]), link("Config", ["Retrieve statistics, new/resolved/unresolved findings"]),
         link("Retrieve statistics, new/resolved/unresolved findings", ["Deliver report"]), link("Deliver report", ["Record execution"], ["Record delivery failure"])))

for fname, wf in (("monitoring", monitoring), ("notifications", notifications), ("regulations", regulations), ("weekly_report", weekly)):
    (OUT / f"{fname}.json").write_text(json.dumps(wf, indent=2, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT / f"{fname}.json", f"({len(wf['nodes'])} nodes)")
