import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.database.db import connect, init_db  # noqa: E402
from backend.services.olostep import ScrapeError, ScrapeResult, set_demo_state  # noqa: E402
from data.demo_catalog import PRODUCTS, render_page  # noqa: E402
from data.seed import bootstrap  # noqa: E402

TENANT = "default"
P1 = next(p for p in PRODUCTS if p["key"] == "choco_almond")


@pytest.fixture()
def dbpath(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    monkeypatch.setenv("DATABASE_PATH", path)
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("BACKEND_API_TOKEN", "test-token")
    monkeypatch.setenv("HTTP_RETRY_BASE_SECONDS", "0")
    return path


@pytest.fixture()
def conn(dbpath):
    c = connect(dbpath)
    init_db(c)
    bootstrap(c, TENANT, with_demo=True)
    yield c
    c.close()


def set_state(conn, state):
    set_demo_state(conn, state)


@dataclass
class Stub:
    """Scraper stub: maps URL -> markdown, or raises ScrapeError. Looks like the real thing to the pipeline."""
    pages: dict
    mode: str = "demo"

    def scrape(self, url):
        v = self.pages.get(url)
        if v is None:
            raise ScrapeError("stub: no page")
        if isinstance(v, Exception):
            raise v
        return ScrapeResult(url, 200, v, "stub", self.mode)


def stub_for(**overrides):
    """Stub serving ONLY product 1, with render_page overrides."""
    return Stub({P1["url"]: render_page(P1, **overrides)})


def run(conn, key, scraper=None, product_ids=None):
    from backend.services.monitor import run_monitoring
    return run_monitoring(conn, TENANT, key, product_ids, "api", scraper=scraper)


def p1_id(conn):
    return conn.execute("SELECT id FROM products WHERE sku=?", (P1["sku"],)).fetchone()["id"]


def findings(conn, status=None):
    sql = "SELECT * FROM findings"
    if status:
        sql += f" WHERE status='{status}'"
    return [dict(r) for r in conn.execute(sql + " ORDER BY id")]


def outbox(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM notification_outbox WHERE finding_id IS NOT NULL ORDER BY id")]
