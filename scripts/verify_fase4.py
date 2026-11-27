"""Audit Exit Gate Fase 4: FastAPI /healthz, Rate Limiter, Gradio UI, CI Workflow, & MCP Server."""

from __future__ import annotations

import argparse
import asyncio
import socket
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}", flush=True)


def _check_offline() -> bool:
    from src.config import get_settings
    from src.ui.gradio_app import create_gradio_blocks
    from src.ui.mcp_tools import (
        cek_kelayakan_dtp_2026,
        hitung_pph21_ter,
        hitung_rekonsiliasi_desember,
    )
    from src.ui.rate_limiter import SlidingWindowRateLimiter

    ok = True
    settings = get_settings()

    required_files = [
        PROJECT_ROOT / "src" / "ui" / "rate_limiter.py",
        PROJECT_ROOT / "src" / "ui" / "mcp_tools.py",
        PROJECT_ROOT / "src" / "ui" / "gradio_app.py",
        PROJECT_ROOT / "src" / "ui" / "api_server.py",
        PROJECT_ROOT / "tests" / "test_ui_and_security.py",
        PROJECT_ROOT / "tests" / "test_agent_evals.py",
        PROJECT_ROOT / ".github" / "workflows" / "eval_ci.yml",
    ]
    missing = [str(p.relative_to(PROJECT_ROOT)) for p in required_files if not p.is_file()]
    files_ok = len(missing) == 0
    _print(
        "PASS" if files_ok else "FAIL",
        "Berkas inti Fase 4 & CI/CD",
        f"{len(required_files)} berkas lengkap" if files_ok else f"Kurang: {missing}",
    )
    ok = ok and files_ok

    # Cek konfigurasi Queue & Rate Limiter
    limiter = SlidingWindowRateLimiter(window_seconds=3600)
    for _ in range(settings.rate_limit_per_ip_per_hour):
        limiter.check_and_consume("192.0.2.55", limit=settings.rate_limit_per_ip_per_hour)
    blocked_16 = not limiter.check_and_consume(
        "192.0.2.55",
        limit=settings.rate_limit_per_ip_per_hour,
    ).allowed
    _print(
        "PASS" if blocked_16 else "FAIL",
        "IP Rate Limiter (15 req/IP/jam)",
        f"limit={settings.rate_limit_per_ip_per_hour}, queue_max={settings.gradio_queue_max_size}, "
        f"concurrency={settings.gradio_concurrency_limit}",
    )
    ok = ok and blocked_16

    # Cek MCP Tools & eksposur skema Gradio
    ter_ok = hitung_pph21_ter(10_000_000, "TK/0").get("pph21_bulanan") == 200_000
    dec_ok = (
        hitung_rekonsiliasi_desember(240_000_000, "K/1", 17_600_000, 3_600_000).get(
            "pph21_desember"
        )
        == 1_510_000
    )
    dtp_ok = cek_kelayakan_dtp_2026(8_500_000, "TK/0", "13111").get("is_eligible_dtp") is True
    tools_ok = ter_ok and dec_ok and dtp_ok

    blocks = create_gradio_blocks(
        graph_getter=lambda: None,
        rate_limiter=limiter,
        enable_queue=False,
    )
    public_tools = sorted(
        dep.api_name
        for dep in blocks.fns.values()
        if getattr(dep, "api_visibility", None) == "public"
    )
    expected_tools = [
        "cari_pasal_pph21",
        "cek_kelayakan_dtp_2026",
        "hitung_pph21_ter",
        "hitung_rekonsiliasi_desember",
    ]
    mcp_reg_ok = tools_ok and public_tools == expected_tools
    _print(
        "PASS" if mcp_reg_ok else "FAIL",
        "Registrasi 4 Public MCP Tools",
        f"tools={public_tools}",
    )
    ok = ok and mcp_reg_ok

    # Cek isi workflow GitHub Actions
    ci_text = (PROJECT_ROOT / ".github" / "workflows" / "eval_ci.yml").read_text(encoding="utf-8")
    ci_ok = (
        "unit-and-security-tests" in ci_text
        and "langsmith-eval-gate" in ci_text
        and "test_agent_evals.py" in ci_text
    )
    _print("PASS" if ci_ok else "FAIL", "GitHub Actions Workflow (eval_ci.yml)", "Job 1 + Job 2")
    ok = ok and ci_ok

    return ok


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _check_live_server_and_mcp() -> bool:
    """Nyalakan Uvicorn lokal sementara, uji /healthz, /docs, UI /, dan klien MCP nyata."""
    import httpx
    import uvicorn
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from src.ui.api_server import create_app

    print(
        "\n=== Uji Live Server FastAPI + Gradio UI + Klien MCP (/gradio_api/mcp/) ===",
        flush=True,
    )
    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    app = create_app(mount_ui=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical")
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve())

    try:
        # Tunggu server siap menerima koneksi
        ready = False
        async with httpx.AsyncClient(timeout=5.0) as client:
            for _ in range(30):
                try:
                    resp = await client.get(f"{base_url}/healthz")
                    if resp.status_code == 200:
                        ready = True
                        break
                except Exception:
                    await asyncio.sleep(0.25)

            if not ready:
                _print("FAIL", "Startup Uvicorn Lokal", "Server tidak merespons /healthz")
                return False

            h_resp = await client.get(f"{base_url}/healthz")
            d_resp = await client.get(f"{base_url}/docs")
            ui_resp = await client.get(f"{base_url}/")

        http_ok = (
            h_resp.status_code == 200
            and h_resp.json().get("status") == "ok"
            and d_resp.status_code == 200
            and ui_resp.status_code == 200
        )
        _print(
            "PASS" if http_ok else "FAIL",
            "HTTP Endpoints (/healthz, /docs, Gradio UI /)",
            f"health={h_resp.status_code}, docs={d_resp.status_code}, ui={ui_resp.status_code}",
        )

        # Koneksi nyata dari klien MCP standar ke /gradio_api/mcp/
        mcp_url = f"{base_url}/gradio_api/mcp/"
        tool_names: list[str] = []
        call_ok = False
        call_preview = ""

        async def _probe_mcp() -> None:
            nonlocal tool_names, call_ok, call_preview
            async with (
                streamablehttp_client(mcp_url) as (read_stream, write_stream, _),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                tools_result = await session.list_tools()
                tool_names = sorted(t.name for t in tools_result.tools)

                ter_tool_name = next(
                    (n for n in tool_names if "hitung_pph21_ter" in n),
                    None,
                )
                if ter_tool_name:
                    call_res: Any = await session.call_tool(
                        ter_tool_name,
                        arguments={"gaji_bruto": 10_000_000, "status_ptkp": "TK/0"},
                    )
                    raw_txt = " ".join(
                        getattr(c, "text", str(c)) for c in (call_res.content or [])
                    )
                    call_ok = "200000" in raw_txt
                    call_preview = raw_txt[:100]

        await asyncio.wait_for(_probe_mcp(), timeout=15.0)
        mcp_ok = len(tool_names) >= 4 and call_ok
        _print(
            "PASS" if mcp_ok else "FAIL",
            "Live MCP Client Handshake (/gradio_api/mcp/)",
            f"tools={tool_names}, call_ter_ok={call_ok} ({call_preview})",
        )
        return http_ok and mcp_ok
    finally:
        await asyncio.sleep(0.2)
        server.should_exit = True
        try:
            await asyncio.wait_for(serve_task, timeout=3.0)
        except TimeoutError:
            server.force_exit = True
            serve_task.cancel()


def main(*, check_live: bool = False) -> int:
    """Entrypoint CLI audit Exit Gate Fase 4 (lokal & live server + MCP handshake)."""
    print("=== Audit Exit Gate Fase 4: PajakAI Copilot ===\n")
    ok = _check_offline()
    if check_live:
        live_ok = asyncio.run(_check_live_server_and_mcp())
        ok = ok and live_ok
    print()
    if ok:
        print("HASIL: SEMUA EXIT GATE FASE 4 LULUS 100%.")
        return 0
    print("HASIL: ADA KOMPONEN FASE 4 YANG BELUM LULUS.")
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit Exit Gate Fase 4 PajakAI Copilot")
    parser.add_argument("--check-live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(main(check_live=args.check_live))
