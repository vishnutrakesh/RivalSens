"""RivalSens AI backend. Run:  uvicorn backend.main:app --port 8000"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from backend.config import get_settings
from backend.database.db import connect, init_db
from backend.logging_setup import get_logger, setup_logging
from backend.routes import catalog, operations, system

log = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    s = get_settings()
    conn = connect()
    init_db(conn)
    from data.seed import bootstrap          # idempotent: rules + reference regs (+ fictional demo data in DEMO MODE)
    bootstrap(conn)
    conn.close()
    log.info("RivalSens started", extra={"mode": s.mode, "db": s.database_path})
    if not s.effective_token:
        log.error("BACKEND_API_TOKEN is not set: protected endpoints will return 503 until it is configured")
    yield


app = FastAPI(
    title="RivalSens AI API",
    version=system.VERSION,
    description="Evidence-backed compliance monitoring for Indian packaged-food brands. "
                "All endpoints except /health require `Authorization: Bearer <BACKEND_API_TOKEN>`. "
                "Findings are potential discrepancies for human review — never legal determinations.",
    lifespan=lifespan,
)
app.include_router(system.public)
app.include_router(system.router)
app.include_router(catalog.router)
app.include_router(operations.router)


@app.exception_handler(Exception)
async def unhandled(_, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse(status_code=500, content={"detail": "internal error; see server logs"})
