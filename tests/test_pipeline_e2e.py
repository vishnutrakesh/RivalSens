"""The demo pipeline through the HTTP API, from an EMPTY database:
Crustdata discovery -> confirm company -> Olostep extraction -> checks -> SQLite -> outbox -> claim/ack (as n8n does) -> reset."""
from fastapi.testclient import TestClient

H = {"Authorization": "Bearer test-token"}


def test_discovery_to_alert_pipeline(dbpath):
    from backend.main import app
    with TestClient(app) as c:
        assert c.get("/products", headers=H).json()["products"] == []          # app starts empty: nothing pre-seeded

        found = c.post("/companies/discover", json={"query": "protein bar", "limit": 5}, headers=H).json()
        assert "FICTIONAL" in found["source"]                                     # demo data is labelled at the source
        pp = next(r for r in found["results"] if r["domain"] == "proteinpeak-foods.example")

        conf = c.post("/companies", json={k: pp[k] for k in ("name", "domain")} | {"enrich": False}, headers=H)
        assert conf.status_code == 201 and conf.json()["products_added"] == 2
        assert {t["product_id"] for t in c.get("/monitor/targets", headers=H).json()["targets"]}   # monitorable now

        assert c.post("/monitor/run", json={"run_key": "e2e-1"}, headers=H).json()["findings_opened"] == 0
        c.post("/demo/state", json={"state": "changed"}, headers=H)
        assert c.post("/monitor/run", json={"run_key": "e2e-2"}, headers=H).json()["findings_opened"] == 2

        claimed = c.post("/notifications/claim", json={"limit": 10, "worker": "n8n"}, headers=H).json()["events"]
        assert len(claimed) == 2 and all("DEMO DATA" in e["message"] for e in claimed)
        for e in claimed:
            r = c.post(f"/notifications/{e['id']}/ack", json={"claim_token": e["claim_token"], "outcome": "sent"}, headers=H)
            assert r.status_code == 200
        assert {e["status"] for e in c.get("/notifications", headers=H).json()["notifications"]} == {"SENT"}

        stats = c.get("/dashboard/stats", headers=H).json()
        assert stats["products_monitored"] == 2

        c.post("/demo/reset", headers=H)                                          # replayable from discovery again
        assert c.get("/companies", headers=H).json()["companies"] == []
        assert c.get("/findings", headers=H).json()["findings"] == []
