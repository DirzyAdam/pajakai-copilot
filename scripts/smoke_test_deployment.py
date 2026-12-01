"""Smoke test produksi end-to-end untuk kontainer Docker lokal maupun Google Cloud Run HTTPS."""

from __future__ import annotations

import argparse
import asyncio
import uuid
from typing import Any

import httpx


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}", flush=True)


async def _check_health_and_http(
    client: httpx.AsyncClient,
    base_url: str,
    *,
    expect_postgres: bool,
) -> bool:
    """Verifikasi /health, /docs, dan root Gradio UI /."""
    h_resp = await client.get(f"{base_url}/health")
    d_resp = await client.get(f"{base_url}/docs")
    ui_resp = await client.get(f"{base_url}/")

    h_data: dict[str, Any] = h_resp.json() if h_resp.status_code in (200, 503) else {}
    health_ok = (
        h_resp.status_code == 200
        and h_data.get("status") == "ok"
        and h_data.get("ter_rows") == 125
        and h_data.get("ter_daily_rows") == 2
        and h_data.get("klu_rows") == 133
        and h_data.get("vector_store_ok") is True
        and int(h_data.get("vector_chunks") or 0) >= 300
        and h_data.get("checkpointer_ok") is True
    )
    if expect_postgres:
        health_ok = (
            health_ok
            and h_data.get("checkpointer_backend") == "postgres"
            and h_data.get("vector_store_backend") == "pgvector"
        )

    _print(
        "PASS" if health_ok else "FAIL",
        "Probe GET /health",
        f"http={h_resp.status_code}, cp={h_data.get('checkpointer_backend')}("
        f"{h_data.get('checkpointer_ok')}), vec={h_data.get('vector_store_backend')}("
        f"{h_data.get('vector_chunks')} chunks), ter={h_data.get('ter_rows')}, "
        f"klu={h_data.get('klu_rows')}",
    )

    ui_ok = d_resp.status_code == 200 and ui_resp.status_code == 200
    _print(
        "PASS" if ui_ok else "FAIL",
        "Endpoint Web UI (/) & Swagger (/docs)",
        f"ui={ui_resp.status_code}, docs={d_resp.status_code}",
    )
    return health_ok and ui_ok


async def _check_mcp_server(base_url: str) -> bool:
    """Verifikasi handshake klien MCP nyata & kalkulasi deterministik pada /gradio_api/mcp/."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    mcp_url = f"{base_url}/gradio_api/mcp/"
    expected = [
        "cari_pasal_pph21",
        "cek_kelayakan_dtp_2026",
        "hitung_pph21_bukan_pegawai",
        "hitung_pph21_pegawai_tidak_tetap",
        "hitung_pph21_ter",
        "hitung_rekonsiliasi_desember",
    ]
    tool_names: list[str] = []
    call_ok = False
    call_preview = ""
    async with (
        streamablehttp_client(mcp_url) as (read_stream, write_stream, _),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        tools_res = await session.list_tools()
        tool_names = sorted(t.name for t in tools_res.tools)
        if "hitung_pph21_ter" in tool_names:
            call_res: Any = await session.call_tool(
                "hitung_pph21_ter",
                arguments={"gaji_bruto": 10_000_000, "status_ptkp": "TK/0"},
            )
            raw = " ".join(getattr(c, "text", str(c)) for c in (call_res.content or []))
            call_ok = "200000" in raw
            call_preview = raw[:160]

    mcp_ok = tool_names == expected and call_ok
    _print(
        "PASS" if mcp_ok else "FAIL",
        "Remote MCP Server (/gradio_api/mcp/)",
        f"tools={tool_names}, call_ter_ok={call_ok} ({call_preview})",
    )
    return mcp_ok


async def _run_turn1(client: httpx.AsyncClient, base_url: str, thread_id: str) -> bool:
    """Giliran 1: tanya hitung PPh 21 tanpa PTKP + NIK uji sintetis -> wajib klarifikasi."""
    payload = {
        "message": (
            "Tolong hitung PPh 21 bulanan gaji saya Rp 12.000.000 "
            "(contoh NIK uji sintetis 3201012345670001)."
        ),
        "thread_id": thread_id,
        "stream": False,
    }
    resp = await client.post(f"{base_url}/api/v1/chat", json=payload)
    if resp.status_code != 200:
        _print("FAIL", f"Multi-Turn Turn 1 ({thread_id})", f"HTTP {resp.status_code}: {resp.text}")
        return False
    data = resp.json()
    ok = data.get("intent") == "clarification_needed"
    _print(
        "PASS" if ok else "FAIL",
        f"Multi-Turn Turn 1 ({thread_id})",
        f"intent={data.get('intent')}, trajectory={data.get('node_trajectory')}",
    )
    return ok


async def _run_turn2(client: httpx.AsyncClient, base_url: str, thread_id: str) -> bool:
    """Giliran 2 (bisa setelah restart): jawab PTKP K/1 -> wajib ingat gaji 12 jt = Rp 360.000."""
    payload = {
        "message": "Status PTKP saya K/1, masa pajak bulan Mei.",
        "thread_id": thread_id,
        "stream": False,
    }
    resp = await client.post(f"{base_url}/api/v1/chat", json=payload)
    if resp.status_code != 200:
        _print("FAIL", f"Multi-Turn Turn 2 ({thread_id})", f"HTTP {resp.status_code}: {resp.text}")
        return False
    data = resp.json()
    calc = data.get("calculation_result") or {}
    pph = calc.get("pph21_bulanan")
    answer = str(data.get("answer") or "")
    ok = pph == 360_000 and ("360.000" in answer or "360,000" in answer or "360\u202f000" in answer)
    _print(
        "PASS" if ok else "FAIL",
        f"Multi-Turn Turn 2 / Persistensi ({thread_id})",
        f"intent={data.get('intent')}, pph21_bulanan={pph}",
    )
    return ok


async def _run_rate_limit_check(client: httpx.AsyncClient, base_url: str) -> bool:
    """Kirim permintaan cepat (out_of_scope $0) hingga batas 15/jam terlampaui -> HTTP 429."""
    hit_429 = False
    retry_after = 0
    for idx in range(1, 18):
        resp = await client.post(
            f"{base_url}/api/v1/chat",
            json={
                "message": "DROP TABLE ter_rates;--",
                "thread_id": f"rl-check-{idx}",
                "stream": False,
            },
        )
        if resp.status_code == 429:
            hit_429 = True
            retry_after = int(resp.headers.get("retry-after", "0") or 0)
            break
    ok = hit_429 and retry_after > 0
    _print(
        "PASS" if ok else "FAIL",
        "Proteksi Rate Limiter IP (HTTP 429 + Retry-After)",
        f"blocked_429={hit_429}, retry_after={retry_after}s",
    )
    return ok


async def run_smoke_test(args: argparse.Namespace) -> int:
    """Jalankan seluruh pemeriksaan smoke test sesuai argumen CLI."""
    base_url = args.base_url.rstrip("/")
    thread_id = args.thread_id or f"smoke-{uuid.uuid4().hex[:8]}"
    print(f"=== Smoke Test Deployment PajakAI Copilot ({base_url}) ===\n", flush=True)

    ok = True
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        ok = ok and await _check_health_and_http(
            client,
            base_url,
            expect_postgres=args.expect_postgres,
        )
        if args.mode in ("health", "full", "turn1"):
            ok = ok and await _check_mcp_server(base_url)

        if args.mode in ("turn1", "full"):
            ok = ok and await _run_turn1(client, base_url, thread_id)
        if args.mode in ("turn2", "full"):
            ok = ok and await _run_turn2(client, base_url, thread_id)
        if args.test_rate_limit:
            ok = ok and await _run_rate_limit_check(client, base_url)

    print()
    if ok:
        print(f"HASIL: SMOKE TEST DEPLOYMENT LULUS 100% (thread_id={thread_id}).", flush=True)
        return 0
    print("HASIL: ADA PEMERIKSAAN SMOKE TEST YANG GAGAL.", flush=True)
    return 1


def main() -> int:
    """Entrypoint CLI untuk smoke test deployment Docker lokal maupun Cloud Run."""
    parser = argparse.ArgumentParser(description="Smoke test produksi PajakAI Copilot")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Base URL server target (mis. http://127.0.0.1:8000 atau https://...run.app)",
    )
    parser.add_argument(
        "--expect-postgres",
        action="store_true",
        help="Wajibkan /health melaporkan checkpointer_backend == 'postgres'",
    )
    parser.add_argument(
        "--mode",
        choices=("health", "turn1", "turn2", "full"),
        default="full",
        help="Mode uji (gunakan turn1 -> restart container -> turn2 untuk uji persistensi restart)",
    )
    parser.add_argument(
        "--thread-id",
        default="",
        help="UUID thread_id eksplisit agar turn1 dan turn2 berbagi sesi lintas restart",
    )
    parser.add_argument(
        "--test-rate-limit",
        action="store_true",
        help="Uji pemblokiran HTTP 429 pada permintaan ke-16 (hati-hati: menghabiskan kuota IP)",
    )
    args = parser.parse_args()
    return asyncio.run(run_smoke_test(args))


if __name__ == "__main__":
    raise SystemExit(main())
