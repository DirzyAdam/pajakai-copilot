"""Server ASGI Hybrid PajakAI Copilot: FastAPI (/health, /api/v1/chat) + Gradio MCP Server."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import gradio as gr
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.config import Settings, get_settings
from src.graph.state import RESET_SENTINEL
from src.graph.workflow import (
    build_pajak_graph,
    open_checkpointer,
    resolve_checkpointer_backend,
    run_agent_turn,
    stream_agent_turn,
)
from src.rag.pgvector_store import (
    EXPECTED_MIN_VECTOR_CHUNKS,
    close_pgvector_pool,
    probe_pgvector_health,
)
from src.rag.sql_engine import execute_safe_sql
from src.rag.vector_store import load_local_legal_chunks, resolve_vector_store_backend
from src.ui.gradio_app import create_gradio_blocks
from src.ui.rate_limiter import (
    GlobalBudgetRateLimiter,
    SlidingWindowRateLimiter,
    build_api_key_overrides,
    extract_client_ip,
)
from src.ui.theme import CUSTOM_CSS, LAYOUT_HEAD_HTML, build_pajakai_theme

logger = logging.getLogger(__name__)

MAX_API_BODY_BYTES = 64 * 1024  # 64 KB untuk REST API & MCP
MAX_UI_BODY_BYTES = 512 * 1024  # 512 KB untuk UI Gradio (mendukung 30 sesi BrowserState)


class _BodyTooLargeError(Exception):
    """Pengecualian internal ketika payload permintaan melampaui batas ukuran aman."""


class _SecurityHardeningMiddleware:
    """ASGI middleware murni: OWASP security headers, max body size (413), & burst limiter (429)."""

    def __init__(
        self,
        app: Any,
        *,
        settings: Settings,
        http_burst_limiter: SlidingWindowRateLimiter,
        mcp_burst_limiter: SlidingWindowRateLimiter,
    ) -> None:
        self.app = app
        self._settings = settings
        self._http_limiter = http_burst_limiter
        self._mcp_limiter = mcp_burst_limiter

    def _security_headers(self, path: str) -> list[tuple[bytes, bytes]]:
        """Susun daftar header keamanan OWASP (+ HSTS produksi & no-store pada /api/v1/*)."""
        headers: list[tuple[bytes, bytes]] = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"strict-origin-when-cross-origin"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
        ]
        if self._settings.app_env == "production":
            headers.append(
                (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
            )
        if path.startswith("/api/v1/"):
            headers.append((b"cache-control", b"no-store"))
        return headers

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Proses setiap permintaan HTTP tanpa mengganggu WebSocket atau SSE streaming."""
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        raw_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in (scope.get("headers") or [])
        }
        client_tuple = scope.get("client")
        client_host = (
            client_tuple[0]
            if isinstance(client_tuple, (tuple, list)) and client_tuple
            else None
        )
        req_stub = SimpleNamespace(headers=raw_headers, client=SimpleNamespace(host=client_host))
        client_ip = extract_client_ip(
            req_stub,
            trust_proxy=self._settings.trust_proxy_headers,
            trust_proxy_hops=self._settings.trust_proxy_hops,
        )
        sec_headers = self._security_headers(path)
        sec_headers_dict = {k.decode("latin-1"): v.decode("latin-1") for k, v in sec_headers}

        # 1. Batas ukuran body untuk mencegah serangan payload memory-exhaustion (HTTP 413)
        max_bytes = (
            MAX_API_BODY_BYTES
            if path.startswith(("/api/v1/", "/gradio_api/mcp"))
            else MAX_UI_BODY_BYTES
        )
        cl_raw = raw_headers.get("content-length")
        if cl_raw is not None:
            try:
                if int(cl_raw) > max_bytes:
                    resp_413 = JSONResponse(
                        status_code=413,
                        content={
                            "detail": (
                                f"Ukuran payload melebihi batas maksimum ({max_bytes} byte)."
                            )
                        },
                        headers=sec_headers_dict,
                    )
                    await resp_413(scope, receive, send)
                    return
            except ValueError:
                pass

        # 2. Pembatas burst HTTP & MCP per IP (tahan banjir permintaan cepat -> HTTP 429)
        if path.startswith("/gradio_api/mcp"):
            burst = self._mcp_limiter.check_and_consume(
                client_ip, limit=self._settings.mcp_rate_limit_per_minute
            )
        else:
            burst = self._http_limiter.check_and_consume(
                client_ip, limit=self._settings.http_burst_limit_per_minute
            )

        if not burst.allowed:
            resp_429 = JSONResponse(
                status_code=429,
                content={
                    "detail": (
                        f"Terlalu banyak permintaan dalam 1 menit (batas {burst.limit}/menit). "
                        f"Coba kembali dalam {burst.retry_after_seconds} detik."
                    )
                },
                headers={**sec_headers_dict, "Retry-After": str(burst.retry_after_seconds)},
            )
            await resp_429(scope, receive, send)
            return

        # 3. Proteksi chunked transfer body tanpa Content-Length
        received_bytes = 0

        async def _limited_receive() -> dict[str, Any]:
            nonlocal received_bytes
            message = await receive()
            if method in ("POST", "PUT", "PATCH") and message.get("type") == "http.request":
                received_bytes += len(message.get("body") or b"")
                if received_bytes > max_bytes:
                    raise _BodyTooLargeError
            return message

        response_started = False

        async def _send_with_security_headers(message: dict[str, Any]) -> None:
            """Suntikkan header keamanan OWASP pada respons awal ASGI tanpa menimpa header ada."""
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
                existing = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in existing}
                for key_b, val_b in sec_headers:
                    if key_b not in existing_keys:
                        existing.append((key_b, val_b))
                message = {**message, "headers": existing}
            await send(message)

        try:
            await self.app(scope, _limited_receive, _send_with_security_headers)
        except _BodyTooLargeError:
            if not response_started:
                resp_413 = JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Ukuran payload melebihi batas maksimum ({max_bytes} byte)."
                    },
                    headers=sec_headers_dict,
                )
                await resp_413(scope, receive, send)


class HealthResponse(BaseModel):
    """Skema respons readiness/liveness probe GET /health (alias /healthz)."""

    status: str
    app_env: str
    sqlite_ok: bool
    ter_rows: int
    ter_daily_rows: int = 2
    klu_rows: int
    vector_store_backend: str = "local"
    vector_store_ok: bool = True
    vector_chunks: int = 0
    graph_ready: bool
    checkpointer_backend: str = "sqlite"
    checkpointer_ok: bool = True


class ChatRequest(BaseModel):
    """Payload permintaan REST/SSE POST /api/v1/chat."""

    message: str = Field(..., min_length=1, max_length=2000, description="Pertanyaan pajak PPh 21.")
    thread_id: str | None = Field(
        default=None,
        min_length=6,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]{6,64}$",
        description="ID sesi multi-turn (6-64 karakter aman; UUIDv4 otomatis bila kosong).",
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


def create_app(
    *,
    custom_graph: Any = None,
    custom_rate_limiter: SlidingWindowRateLimiter | None = None,
    custom_global_limiter: GlobalBudgetRateLimiter | None = None,
    mount_ui: bool = True,
    health_cache_ttl: float = 10.0,
) -> FastAPI:
    """Bangun instance FastAPI produksi lengkap dengan security middleware, Gradio UI, & MCP."""
    settings = get_settings()
    rate_limiter = custom_rate_limiter or SlidingWindowRateLimiter(window_seconds=3600)
    global_limiter = custom_global_limiter or GlobalBudgetRateLimiter(
        hourly_limit=settings.global_rate_limit_per_hour,
        daily_limit=settings.global_rate_limit_per_day,
    )
    http_burst_limiter = SlidingWindowRateLimiter(window_seconds=60)
    mcp_burst_limiter = SlidingWindowRateLimiter(window_seconds=60)
    health_cache: dict[str, Any] = {"key": None, "expires_at": 0.0, "status": 200, "content": None}

    @asynccontextmanager
    async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Kelola siklus hidup checkpointer, kompilasi StateGraph, dan graceful close pool Neon."""
        if custom_graph is not None:
            application.state.checkpointer = None
            application.state.checkpointer_backend = "custom"
            application.state.vector_store_backend = "local"
            application.state.pajak_graph = custom_graph
            yield
            return
        backend = resolve_checkpointer_backend(settings=settings)
        vs_backend = resolve_vector_store_backend(settings=settings)
        try:
            async with open_checkpointer() as checkpointer:
                application.state.checkpointer = checkpointer
                application.state.checkpointer_backend = backend
                application.state.vector_store_backend = vs_backend
                application.state.pajak_graph = build_pajak_graph(
                    checkpointer=checkpointer,
                    enable_reflection=True,
                )
                yield
        finally:
            close_pgvector_pool()

    app = FastAPI(
        title="PajakAI Copilot API",
        version="1.2.0",
        description=(
            "REST & SSE API untuk simulasi dan verifikasi PPh 21 Orang Pribadi Indonesia "
            "(Pegawai Tetap, Pegawai Tidak Tetap / Pekerja Lepas, & Bukan Pegawai / Freelancer "
            "— PP 58/2023, PMK 168/2023, & Insentif DTP 2026 PMK 105/2025) berbasis LangGraph."
        ),
        lifespan=_lifespan,
    )
    app.add_middleware(
        _SecurityHardeningMiddleware,
        settings=settings,
        http_burst_limiter=http_burst_limiter,
        mcp_burst_limiter=mcp_burst_limiter,
    )
    app.state.rate_limiter = rate_limiter
    app.state.global_limiter = global_limiter
    app.state.http_burst_limiter = http_burst_limiter
    app.state.mcp_burst_limiter = mcp_burst_limiter
    if custom_graph is not None:
        app.state.pajak_graph = custom_graph

    def _get_graph() -> Any:
        graph = getattr(app.state, "pajak_graph", None)
        if graph is None:
            # Fallback aman bila dipanggil tanpa lifespan pada pengujian ringan
            graph = build_pajak_graph(checkpointer=None, enable_reflection=True)
            app.state.pajak_graph = graph
        return graph

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    @app.get("/healthz", response_model=HealthResponse, tags=["System"], include_in_schema=False)
    async def healthz() -> JSONResponse:
        """Readiness & liveness probe ber-cache TTL 10 detik untuk melindungi kuota Neon."""
        default_backend = (
            "custom"
            if custom_graph is not None
            else resolve_checkpointer_backend(settings=settings)
        )
        default_vs_backend = (
            "local"
            if custom_graph is not None
            else resolve_vector_store_backend(settings=settings)
        )
        cp_backend = str(getattr(app.state, "checkpointer_backend", default_backend))
        vs_backend = str(getattr(app.state, "vector_store_backend", default_vs_backend))
        cp_obj = getattr(app.state, "checkpointer", None)
        cache_key = (cp_backend, vs_backend, id(cp_obj))
        now = time.monotonic()

        if (
            health_cache_ttl > 0
            and health_cache["content"] is not None
            and health_cache["key"] == cache_key
            and now < health_cache["expires_at"]
        ):
            return JSONResponse(
                status_code=int(health_cache["status"]),
                content=health_cache["content"],
            )

        sqlite_ok = False
        ter_rows = 0
        ter_daily_rows = 0
        klu_rows = 0
        try:
            r_ter = execute_safe_sql("SELECT COUNT(*) AS cnt FROM ter_rates")
            r_td = execute_safe_sql("SELECT COUNT(*) AS cnt FROM ter_daily_rates")
            r_klu = execute_safe_sql("SELECT COUNT(*) AS cnt FROM klu_dtp_2026")
            ter_rows = int(r_ter["rows"][0]["cnt"])
            ter_daily_rows = int(r_td["rows"][0]["cnt"])
            klu_rows = int(r_klu["rows"][0]["cnt"])
            sqlite_ok = ter_rows == 125 and ter_daily_rows == 2 and klu_rows == 133
        except Exception:
            sqlite_ok = False

        graph_ready = _get_graph() is not None
        cp_pool = getattr(cp_obj, "conn", None)

        checkpointer_ok = True
        vector_store_ok = False
        vector_chunks = 0

        if cp_backend == "postgres" and vs_backend == "pgvector":
            # Gabungkan probe checkpointer & pgvector dalam 1 koneksi agar hemat CU Neon
            if cp_pool is not None and hasattr(cp_pool, "connection"):
                try:
                    async with cp_pool.connection(timeout=5.0) as conn, conn.cursor() as cur:
                        await cur.execute("SELECT 1;")
                        row = await cur.fetchone()
                        checkpointer_ok = bool(row and row[0] == 1)
                        await cur.execute("SELECT COUNT(*) FROM legal_chunks;")
                        cnt_row = await cur.fetchone()
                        vector_chunks = int(cnt_row[0]) if cnt_row else 0
                        vector_store_ok = vector_chunks >= EXPECTED_MIN_VECTOR_CHUNKS
                except Exception:
                    checkpointer_ok = False
                    vector_store_ok = False
            else:
                checkpointer_ok = False
                vector_store_ok = False
        else:
            if cp_backend == "postgres":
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

            if vs_backend == "pgvector":
                vector_store_ok, vector_chunks = await asyncio.to_thread(probe_pgvector_health)
            else:
                try:
                    chunks = load_local_legal_chunks()
                    vector_chunks = len(chunks)
                    vector_store_ok = vector_chunks >= EXPECTED_MIN_VECTOR_CHUNKS
                except Exception:
                    vector_chunks = 0
                    vector_store_ok = False

        healthy = sqlite_ok and vector_store_ok and graph_ready and checkpointer_ok
        payload = HealthResponse(
            status="ok" if healthy else "degraded",
            app_env=settings.app_env,
            sqlite_ok=sqlite_ok,
            ter_rows=ter_rows,
            ter_daily_rows=ter_daily_rows,
            klu_rows=klu_rows,
            vector_store_backend=vs_backend,
            vector_store_ok=vector_store_ok,
            vector_chunks=vector_chunks,
            graph_ready=graph_ready,
            checkpointer_backend=cp_backend,
            checkpointer_ok=checkpointer_ok,
        )
        status_code = 200 if healthy else 503
        dumped = payload.model_dump()
        if health_cache_ttl > 0:
            health_cache["key"] = cache_key
            health_cache["expires_at"] = now + health_cache_ttl
            health_cache["status"] = status_code
            health_cache["content"] = dumped
        return JSONResponse(status_code=status_code, content=dumped)

    @app.post("/api/v1/chat", response_model=ChatResponse, tags=["Agent"])
    async def chat_endpoint(
        body: ChatRequest,
        request: Request,
        x_google_api_key: str | None = Header(default=None, include_in_schema=False),
        x_groq_api_key: str | None = Header(default=None, include_in_schema=False),
    ) -> Any:
        """Jalankan satu giliran konsultasi PajakAI Copilot (mendukung JSON maupun SSE)."""
        has_raw_byok = bool((x_google_api_key or "").strip() or (x_groq_api_key or "").strip())
        overrides = build_api_key_overrides(x_google_api_key, x_groq_api_key)
        if has_raw_byok and overrides is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Format header BYOK tidak valid. Gunakan kunci Google AI Studio berawalan "
                    "'AIza...' atau kunci Groq berawalan 'gsk_...'."
                ),
            )
        quota = (
            settings.byok_rate_limit_per_ip_per_hour
            if overrides
            else settings.rate_limit_per_ip_per_hour
        )
        client_ip = extract_client_ip(
            request,
            trust_proxy=settings.trust_proxy_headers,
            trust_proxy_hops=settings.trust_proxy_hops,
        )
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

        # Kuota global lintas-IP hanya membatasi kunci demo server (pengguna BYOK tidak terdampak)
        if overrides is None:
            global_rl = global_limiter.check_and_consume()
            if not global_rl.allowed:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "Kuota demo publik global server sementara tercapai. "
                        f"Coba kembali dalam {global_rl.retry_after_seconds} detik "
                        "atau kirim header BYOK (X-Google-Api-Key / X-Groq-Api-Key) milik Anda."
                    ),
                    headers={"Retry-After": str(global_rl.retry_after_seconds)},
                )

        tid = (body.thread_id or "").strip() or str(uuid.uuid4())
        graph = _get_graph()

        if body.stream:

            async def _sse_generator() -> AsyncIterator[str]:
                """Stream event status LangGraph v2, ringkasan final JSON, dan sentinel [DONE]."""
                final_ans = ""
                intent_val: str | None = None
                calc_val: dict[str, Any] | None = None
                cits: list[str] = []
                traj: list[str] = []

                try:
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
                                if not isinstance(upd, dict):
                                    traj.append(node_name)
                                    continue
                                upd_traj = upd.get("node_trajectory")
                                if isinstance(upd_traj, list) and upd_traj:
                                    traj.extend(
                                        str(n) for n in upd_traj if n and n != RESET_SENTINEL
                                    )
                                else:
                                    traj.append(node_name)
                                if upd.get("router_decision") is not None:
                                    intent_val = getattr(
                                        upd["router_decision"], "intent", intent_val
                                    )
                                if upd.get("calculation_result") is not None:
                                    calc_val = upd["calculation_result"]
                                if upd.get("retrieved_legal_docs"):
                                    cits = [d["citation"] for d in upd["retrieved_legal_docs"]]
                                if upd.get("final_answer"):
                                    final_ans = str(upd["final_answer"])
                except Exception as exc:
                    logger.warning("Gagal streaming /api/v1/chat (%s)", type(exc).__name__)
                    err_frame = json.dumps(
                        {
                            "type": "error",
                            "message": (
                                "Terjadi gangguan sementara pada layanan simulasi. "
                                "Silakan coba lagi atau periksa API key BYOK Anda."
                            ),
                        },
                        ensure_ascii=False,
                    )
                    yield f"data: {err_frame}\n\n"
                    yield "data: [DONE]\n\n"
                    return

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

        try:
            state = await run_agent_turn(
                graph,
                body.message,
                thread_id=tid,
                api_key_overrides=overrides,
            )
        except Exception as exc:
            logger.warning("Gagal eksekusi /api/v1/chat (%s)", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail=(
                    "Layanan simulasi sementara tidak tersedia. "
                    "Silakan coba beberapa saat lagi atau periksa API key BYOK Anda."
                ),
            ) from exc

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
        blocks = create_gradio_blocks(
            graph_getter=_get_graph,
            rate_limiter=rate_limiter,
            global_limiter=global_limiter,
        )
        gr.mount_gradio_app(
            app,
            blocks,
            path="/",
            mcp_server=True,
            theme=build_pajakai_theme(),
            css=CUSTOM_CSS,
            head=LAYOUT_HEAD_HTML,
            footer_links=[
                {"label": "Swagger API (/docs)", "url": "/docs"},
                {"label": "Health Check (/health)", "url": "/health"},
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
