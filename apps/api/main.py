"""FastAPI application entrypoint with durable AsyncPostgresSaver lifespan & UI serving."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psycopg
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from apps.api.routes_audit import metrics_router
from apps.api.routes_audit import router as audit_router
from apps.api.routes_diffs import router as diffs_router
from apps.api.routes_reviews import router as reviews_router
from apps.api.schemas import HealthResponse
from engine.graph import (
    async_postgres_checkpointer,
    build_compliance_graph,
    configure_async_event_loop_policy,
)
from mcp_servers import compliance_ro, governance_rw

load_dotenv()
configure_async_event_loop_policy()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"
DEFAULT_RO_DSN = "postgresql://regdiff_ro:regdiff_ro_dev_pass@localhost:5433/regdiff"
DEFAULT_QDRANT_URL = "http://127.0.0.1:6333"
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage durable AsyncPostgresSaver checkpointer and compiled LangGraph lifecycle."""
    configure_async_event_loop_policy()
    rw_dsn = os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)
    async with async_postgres_checkpointer(rw_dsn) as checkpointer:
        app.state.checkpointer = checkpointer
        app.state.graph = build_compliance_graph(checkpointer=checkpointer)
        yield


def create_app() -> FastAPI:
    """Factory creating a configured RegDiff-MCP FastAPI application."""
    configure_async_event_loop_policy()
    application = FastAPI(
        title="RegDiff-MCP Compliance & HITL API",
        version="0.1.0",
        description=(
            "Deterministic regulatory clause diffing, Hybrid RAG mapping, "
            "Adversarial Critic verification, and crash-safe PostgreSQL HITL governance."
        ),
        lifespan=lifespan,
    )

    application.include_router(diffs_router)
    application.include_router(reviews_router)
    application.include_router(audit_router)
    application.include_router(metrics_router)

    if UI_DIR.exists():
        application.mount("/ui", StaticFiles(directory=str(UI_DIR)), name="ui")

    @application.get("/", include_in_schema=False)
    async def serve_ui_index() -> FileResponse:
        return FileResponse(UI_DIR / "index.html")

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    async def health_check() -> HealthResponse:
        details: dict[str, str] = {}
        pg_rw_ok = False
        pg_ro_ok = False
        qdrant_ok = False

        try:
            rw_dsn = os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)
            with psycopg.connect(rw_dsn, connect_timeout=2) as c:
                with c.cursor() as cur:
                    cur.execute("SELECT 1")
                    pg_rw_ok = cur.fetchone() == (1,)
        except Exception as exc:
            details["postgres_rw"] = str(exc)

        try:
            ro_dsn = os.getenv("REGDIFF_RO_DSN", DEFAULT_RO_DSN)
            with psycopg.connect(ro_dsn, connect_timeout=2) as c:
                with c.cursor() as cur:
                    cur.execute("SELECT 1")
                    pg_ro_ok = cur.fetchone() == (1,)
        except Exception as exc:
            details["postgres_ro"] = str(exc)

        qdrant_url = os.getenv("QDRANT_URL", DEFAULT_QDRANT_URL).rstrip("/")
        try:
            resp = httpx.get(f"{qdrant_url}/readyz", timeout=2.0)
            qdrant_ok = resp.status_code == 200
        except Exception as exc:
            details["qdrant"] = str(exc)

        ro_tools = await compliance_ro.mcp.list_tools()
        rw_tools = await governance_rw.mcp.list_tools()

        healthy = pg_rw_ok and pg_ro_ok and qdrant_ok and len(ro_tools) > 0 and len(rw_tools) > 0
        return HealthResponse(
            status="ok" if healthy else "degraded",
            postgres_rw=pg_rw_ok,
            postgres_ro=pg_ro_ok,
            qdrant=qdrant_ok,
            mcp_compliance_ro_tools=len(ro_tools),
            mcp_governance_rw_tools=len(rw_tools),
            details=details,
        )

    return application


app = create_app()


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    """Return SelectorEventLoop required by async psycopg/AsyncPostgresSaver on Windows."""
    return asyncio.SelectorEventLoop()


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start uvicorn with SelectorEventLoop configured for async psycopg."""
    configure_async_event_loop_policy()
    uvicorn.run(
        "apps.api.main:app",
        host=host,
        port=port,
        loop="apps.api.main:selector_loop_factory",
        reload=False,
    )


if __name__ == "__main__":
    run_server()
