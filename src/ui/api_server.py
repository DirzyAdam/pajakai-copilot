"""Server ASGI Hybrid PajakAI Copilot: FastAPI (/healthz, /api/v1/chat) + Gradio MCP Server."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import gradio as gr
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.config import PROJECT_ROOT, get_settings
from src.graph.workflow import (
    build_pajak_graph,
    open_checkpointer,
    resolve_checkpointer_backend,
    run_agent_turn,
    stream_agent_turn,
)
from src.rag.sql_engine import execute_safe_sql
from src.ui.gradio_app import create_gradio_blocks
from src.ui.rate_limiter import (
    SlidingWindowRateLimiter,
    build_api_key_overrides,
    extract_client_ip,
)
from src.ui.theme import CUSTOM_CSS, build_pajakai_theme


class HealthResponse(BaseModel):
    """Skema respons readiness/liveness probe GET /healthz."""

    status: str
    app_env: str
    sqlite_ok: bool
    ter_rows: int
    klu_rows: int
    faiss_ok: bool
    graph_ready: bool
    checkpointer_backend: str = "sqlite"
    checkpointer_ok: bool = True


class ChatRequest(BaseModel):
    """Payload permintaan REST/SSE POST /api/v1/chat."""

    message: str = Field(..., min_length=1, max_length=2000, description="Pertanyaan pajak PPh 21.")
    thread_id: str | None = Field(
        default=None,
        max_length=128,
        description="UUID sesi percakapan multi-turn (dibuat otomatis bila kosong).",
    )
    stream: bool = Field(
        default=False,
        description="Aktifkan true untuk menerima Server-Sent Events (text/event-stream).",
    )


class ChatResponse(BaseModel):
    """Skema respons JSON sinkron/asinkron dari POST /api/v1/chat."""

    thread_id: str
    answer: str
    intent: str | None = None
    calculation_result: dict[str, Any] | None = None
    citations: list[str] = Field(default_factory=list)
    node_trajectory: list[str] = Field(default_factory=list)


def _resolve_faiss_dir() -> Path:
    settings = get_settings()
    p = settings.faiss_index_path
    return (p if p.is_absolute() else PROJECT_ROOT / p).resolve()


def create_app(
    *,
    custom_graph: Any = None,
    custom_rate_limiter: SlidingWindowRateLimiter | None = None,
    mount_ui: bool = True,
) -> FastAPI:
    """Bangun instance FastAPI produksi lengkap dengan mount Gradio UI & MCP Server."""
    settings = get_settings()
    rate_limiter = custom_rate_limiter or SlidingWindowRateLimiter(window_seconds=3600)

    @asynccontextmanager
    async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
        if custom_graph is not None:
            application.state.checkpointer = None
            application.state.checkpointer_backend = "custom"
            application.state.pajak_graph = custom_graph
            yield
            return
        backend = resolve_checkpointer_backend(settings=settings)
        async with open_checkpointer() as checkpointer:
            application.state.checkpointer = checkpointer
            application.state.checkpointer_backend = backend
            application.state.pajak_graph = build_pajak_graph(
                checkpointer=checkpointer,
                enable_reflection=True,
            )
            yield

    app = FastAPI(
        title="PajakAI Copilot API",
        version="1.0.0",
        description=(
            "REST & SSE API untuk simulasi dan verifikasi PPh 21 Pegawai Tetap Indonesia "
            "(PP 58/2023, PMK 168/2023, & Insentif DTP 2026 PMK 105/2025) berbasis LangGraph."
        ),
        lifespan=_lifespan,
    )
    app.state.rate_limiter = rate_limiter
    if custom_graph is not None:
        app.state.pajak_graph = custom_graph

    def _get_graph() -> Any:
        graph = getattr(app.state, "pajak_graph", None)
        if graph is None:
            # Fallback aman bila dipanggil tanpa lifespan pada pengujian ringan
            graph = build_pajak_graph(checkpointer=None, enable_reflection=True)
            app.state.pajak_graph = graph
        return graph

    @app.get("/healthz", response_model=HealthResponse, tags=["System"])
    async def healthz() -> JSONResponse:
        """Readiness & liveness probe untuk kontainer Cloud Run / Railway / Render."""
        sqlite_ok = False
        ter_rows = 0
        klu_rows = 0
        try:
            r_ter = execute_safe_sql("SELECT COUNT(*) AS cnt FROM ter_rates")
            r_klu = execute_safe_sql("SELECT COUNT(*) AS cnt FROM klu_dtp_2026")
            ter_rows = int(r_ter["rows"][0]["cnt"])
            klu_rows = int(r_klu["rows"][0]["cnt"])
            sqlite_ok = ter_rows == 125 and klu_rows == 133
        except Exception:
            sqlite_ok = False

        faiss_dir = _resolve_faiss_dir()
        faiss_ok = (faiss_dir / "index.faiss").is_file() and (faiss_dir / "index.pkl").is_file()
        graph_ready = _get_graph() is not None

        default_backend = (
            "custom"
            if custom_graph is not None
            else resolve_checkpointer_backend(settings=settings)
        )
        cp_backend = str(getattr(app.state, "checkpointer_backend", default_backend))
        checkpointer_ok = True
        if cp_backend == "postgres":
            cp_obj = getattr(app.state, "checkpointer", None)
            cp_pool = getattr(cp_obj, "conn", None)
            if cp_pool is not None and hasattr(cp_pool, "connection"):
                try:
                    async with cp_pool.connection(timeout=5.0) as conn, conn.cursor() as cur:
                        await cur.execute("SELECT 1;")
                        row = await cur.fetchone()
                        checkpointer_ok = bool(row and row[0] == 1)
                except Exception:
                    checkpointer_ok = False
            else:
                checkpointer_ok = False

        healthy = sqlite_ok and faiss_ok and graph_ready and checkpointer_ok
        payload = HealthResponse(
            status="ok" if healthy else "degraded",
            app_env=settings.app_env,
            sqlite_ok=sqlite_ok,
            ter_rows=ter_rows,
            klu_rows=klu_rows,
            faiss_ok=faiss_ok,
            graph_ready=graph_ready,
            checkpointer_backend=cp_backend,
            checkpointer_ok=checkpointer_ok,
        )
        return JSONResponse(
            status_code=200 if healthy else 503,
            content=payload.model_dump(),
        )

    @app.post("/api/v1/chat", response_model=ChatResponse, tags=["Agent"])
    async def chat_endpoint(
        body: ChatRequest,
        request: Request,
        x_google_api_key: str | None = Header(default=None, include_in_schema=False),
        x_groq_api_key: str | None = Header(default=None, include_in_schema=False),
    ) -> Any:
        """Jalankan satu giliran konsultasi PajakAI Copilot (mendukung JSON maupun SSE)."""
        overrides = build_api_key_overrides(x_google_api_key, x_groq_api_key)
        quota = (
            settings.byok_rate_limit_per_ip_per_hour
            if overrides
            else settings.rate_limit_per_ip_per_hour
        )
        client_ip = extract_client_ip(request, trust_proxy=settings.trust_proxy_headers)
        rl = rate_limiter.check_and_consume(client_ip, limit=quota)
        if not rl.allowed:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Batas laju {rl.limit} permintaan/jam untuk IP Anda telah tercapai. "
                    f"Coba kembali dalam {rl.retry_after_seconds} detik atau gunakan header BYOK."
                ),
                headers={"Retry-After": str(rl.retry_after_seconds)},
            )

        tid = (body.thread_id or "").strip() or str(uuid.uuid4())
        graph = _get_graph()

        if body.stream:

            async def _sse_generator() -> AsyncIterator[str]:
                final_ans = ""
                intent_val: str | None = None
                calc_val: dict[str, Any] | None = None
                cits: list[str] = []
                traj: list[str] = []

                async for chunk in stream_agent_turn(
                    graph,
                    body.message,
                    thread_id=tid,
                    api_key_overrides=overrides,
                ):
                    ctype = chunk.get("type")
                    data = chunk.get("data")
                    if ctype == "custom" and isinstance(data, dict):
                        frame = json.dumps({"type": "status", **data}, ensure_ascii=False)
                        yield f"data: {frame}\n\n"
                    elif ctype == "updates" and isinstance(data, dict):
                        for node_name, upd in data.items():
                            traj.append(node_name)
                            if not isinstance(upd, dict):
                                continue
                            if upd.get("router_decision") is not None:
                                intent_val = getattr(upd["router_decision"], "intent", intent_val)
                            if upd.get("calculation_result") is not None:
                                calc_val = upd["calculation_result"]
                            if upd.get("retrieved_legal_docs"):
                                cits = [d["citation"] for d in upd["retrieved_legal_docs"]]
                            if upd.get("final_answer"):
                                final_ans = str(upd["final_answer"])

                done_frame = json.dumps(
                    {
                        "type": "final",
                        "thread_id": tid,
                        "answer": final_ans,
                        "intent": intent_val,
                        "calculation_result": calc_val,
                        "citations": cits,
                        "node_trajectory": traj,
                    },
                    ensure_ascii=False,
                )
                yield f"data: {done_frame}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(_sse_generator(), media_type="text/event-stream")

        state = await run_agent_turn(
            graph,
            body.message,
            thread_id=tid,
            api_key_overrides=overrides,
        )
        decision = state.get("router_decision")
        docs = state.get("retrieved_legal_docs") or []
        return ChatResponse(
            thread_id=tid,
            answer=str(state.get("final_answer") or ""),
            intent=decision.intent if decision else None,
            calculation_result=state.get("calculation_result"),
            citations=[d["citation"] for d in docs if "citation" in d],
            node_trajectory=list(state.get("node_trajectory") or []),
        )

    if mount_ui:
        blocks = create_gradio_blocks(graph_getter=_get_graph, rate_limiter=rate_limiter)
        gr.mount_gradio_app(
            app,
            blocks,
            path="/",
            mcp_server=True,
            theme=build_pajakai_theme(),
            css=CUSTOM_CSS,
            footer_links=[
                {"label": "Swagger API (/docs)", "url": "/docs"},
                {"label": "Health Check (/healthz)", "url": "/healthz"},
                {"label": "MCP Server", "url": "/gradio_api/mcp/"},
            ],
        )

    return app


_DEFAULT_APP: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """Inisialisasi malas untuk `uvicorn src.ui.api_server:app` agar import unit test instan."""
    global _DEFAULT_APP
    if name == "app":
        if _DEFAULT_APP is None:
            _DEFAULT_APP = create_app()
        return _DEFAULT_APP
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
