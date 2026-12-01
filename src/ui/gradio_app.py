"""Antarmuka Gradio 6.32 PajakAI Copilot: Chat Streaming v2, Kalkulator $0, BYOK, & MCP Server."""

from __future__ import annotations

import html
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any

import gradio as gr
from pydantic import ValidationError

from src.config import get_settings
from src.graph.workflow import delete_thread_checkpoint, stream_agent_turn
from src.rag.sql_engine import execute_safe_sql
from src.schemas import TaxUserInput
from src.ui.chat_history import (
    MAX_SAVED_SESSIONS,
    build_history_radio_choices,
    clear_all_sessions,
    delete_session,
    deserialize_chat_messages,
    get_session_by_id,
    normalize_sessions,
    upsert_session,
)
from src.ui.mcp_tools import (
    cari_pasal_pph21,
    cek_kelayakan_dtp_2026,
    hitung_pph21_bukan_pegawai,
    hitung_pph21_pegawai_tidak_tetap,
    hitung_pph21_ter,
    hitung_rekonsiliasi_desember,
)
from src.ui.rate_limiter import (
    GlobalBudgetRateLimiter,
    SlidingWindowRateLimiter,
    build_api_key_overrides,
    extract_client_ip,
)
from src.ui.theme import (
    CHAT_WELCOME_PLACEHOLDER_HTML,
    CHATBOT_LATEX_DELIMITERS,
    DISCLAIMER_STRIP_HTML,
    HERO_HEADER_HTML,
    NODE_DISPLAY_META,
    PTKP_DROPDOWN_CHOICES,
    build_mcp_snippet_json,
    format_idr,
    format_markdown_for_ui,
    format_node_label,
    render_bukan_pegawai_slip_html,
    render_december_slip_html,
    render_dtp_slip_html,
    render_ter_daily_slip_html,
    render_ter_slip_html,
    render_validation_error_html,
)

EXAMPLE_PROMPTS: tuple[tuple[str, str], ...] = (
    (
        "📊 Simulasi TER + THR",
        "Gaji pokok saya Rp 10.000.000/bulan dan bulan Maret menerima THR Rp 10.000.000, "
        "status PTKP K/0. Berapa potongan PPh 21 bulan Maret?",
    ),
    (
        "💱 Gaji Valas USD (FX Live)",
        "Gaji bulanan saya USD 1,500 dengan status PTKP K/0. Tolong hitung estimasi PPh 21 "
        "bulanannya dalam Rupiah.",
    ),
    (
        "🏭 Cek Insentif DTP 2026",
        "Saya bekerja di pabrik tekstil dengan kode KLU 13111, gaji bruto tetap "
        "Rp 8.500.000/bulan, status TK/0. Apakah saya layak mendapat insentif PPh 21 DTP 2026?",
    ),
    (
        "📖 Tanya Pasal Biaya Jabatan",
        "Bagaimana perlakuan biaya jabatan dan iuran pensiun saat menghitung PPh 21 bulanan "
        "dengan TER dibandingkan saat rekonsiliasi Masa Pajak Terakhir Desember?",
    ),
)

CHAT_STARTER_EXAMPLES: list[dict[str, str]] = [
    {
        "display_text": "📊 Simulasi TER + THR — Gaji Rp 10 jt + THR Rp 10 jt (K/0)",
        "text": EXAMPLE_PROMPTS[0][1],
    },
    {
        "display_text": "💱 Gaji Valas USD — USD 1.500/bulan status K/0 (Kurs Live)",
        "text": EXAMPLE_PROMPTS[1][1],
    },
    {
        "display_text": "🏭 Cek Insentif DTP 2026 — Pabrik Tekstil KLU 13111 · Rp 8,5 jt",
        "text": EXAMPLE_PROMPTS[2][1],
    },
    {
        "display_text": "📖 Tanya Pasal Biaya Jabatan — TER Bulanan vs Desember",
        "text": EXAMPLE_PROMPTS[3][1],
    },
]

TER_SALARY_PRESETS: tuple[tuple[str, int], ...] = (
    ("Rp 6 Jt", 6_000_000),
    ("Rp 8,5 Jt", 8_500_000),
    ("Rp 10 Jt", 10_000_000),
    ("Rp 15 Jt", 15_000_000),
    ("Rp 25 Jt", 25_000_000),
)

DTP_SALARY_PRESETS: tuple[tuple[str, int], ...] = (
    ("Rp 6 Jt", 6_000_000),
    ("Rp 8,5 Jt", 8_500_000),
    ("Rp 10 Jt (Batas)", 10_000_000),
    ("Rp 12 Jt (> Batas)", 12_000_000),
)

FLEX_MODE_CHOICES: list[tuple[str, str]] = [
    ("Pegawai Tidak Tetap — Upah Harian (TER Harian)", "harian"),
    ("Pegawai Tidak Tetap — Borongan / Mingguan / Satuan", "borongan"),
    ("Bukan Pegawai — Freelancer / Tenaga Ahli / Imbalan Jasa", "bukan_pegawai"),
]

# Preset Sub-Tab 4: (lbl, mode, nominal, hari, biaya, katering, pakai_cal, bln, thn, hr_mgg)
FLEX_PRESETS: tuple[tuple[str, str, int, int, int, bool, bool, int, int, int], ...] = (
    ("Harian Rp 210 rb", "harian", 210_000, 1, 0, False, False, 11, 2026, 5),
    ("Harian Rp 500 rb", "harian", 500_000, 1, 0, False, False, 11, 2026, 5),
    ("Borongan Rp 15 Jt (5 hr)", "borongan", 15_000_000, 5, 0, False, False, 11, 2026, 5),
    ("Freelancer Rp 7 Jt", "bukan_pegawai", 7_000_000, 1, 0, False, False, 11, 2026, 5),
    ("Freelancer Nov 2026 (210 rb/hr)", "bukan_pegawai", 210_000, 21, 0, False, True, 11, 2026, 5),
)

CALENDAR_MONTH_CHOICES: list[tuple[str, int]] = [
    ("Januari (1)", 1),
    ("Februari (2)", 2),
    ("Maret (3)", 3),
    ("April (4)", 4),
    ("Mei (5)", 5),
    ("Juni (6)", 6),
    ("Juli (7)", 7),
    ("Agustus (8)", 8),
    ("September (9)", 9),
    ("Oktober (10)", 10),
    ("November (11)", 11),
    ("Desember (12)", 12),
]

WORKDAYS_PER_WEEK_CHOICES: list[tuple[str, int]] = [
    ("5 Hari/Minggu (Sen–Jum)", 5),
    ("6 Hari/Minggu (Sen–Sab)", 6),
    ("7 Hari/Minggu (Penuh)", 7),
]


logger = logging.getLogger(__name__)


def _safe_title_label(raw_title: Any) -> str:
    """Bersihkan judul sesi dari markup HTML sebelum dirender di Markdown status sesi."""
    cleaned = str(raw_title or "Percakapan PPh 21").replace("\r", " ").replace("\n", " ").strip()
    return html.escape(cleaned[:64] or "Percakapan PPh 21")


def _format_ter_readout(gaji_bruto: float, thr: float) -> str:
    """Bangun pita ringkasan HTML nominal gaji, THR, dan total bruto untuk Tab TER."""
    gaji_v = float(gaji_bruto or 0)
    thr_v = float(thr or 0)
    total_v = gaji_v + thr_v
    return (
        "<div class='pajakai-readout'>"
        f"<span>Gaji: <strong>{format_idr(gaji_v)}</strong> · "
        f"THR/Bonus: <strong>{format_idr(thr_v)}</strong></span>"
        f"<span>Total Bruto: <strong>{format_idr(total_v)}</strong></span>"
        "</div>"
    )


def _format_dtp_readout(gaji_tetap: float, thr: float, kode_klu: str) -> str:
    """Bangun pita ringkasan HTML bruto tetap, THR, dan KLU (ter-escape XSS) untuk Tab DTP."""
    gaji_v = float(gaji_tetap or 0)
    thr_v = float(thr or 0)
    klu_clean = html.escape((kode_klu or "").strip() or "-")
    batas_note = "≤ Rp 10 jt" if gaji_v <= 10_000_000 else "> Rp 10 jt"
    return (
        "<div class='pajakai-readout'>"
        f"<span>Bruto Tetap: <strong>{format_idr(gaji_v)}</strong> ({batas_note}) · "
        f"THR: <strong>{format_idr(thr_v)}</strong></span>"
        f"<span>KLU: <strong>{klu_clean}</strong></span>"
        "</div>"
    )


def _format_dec_readout(
    bruto_tahunan: float,
    dipotong_jan_nov: float,
    bulan_kerja: int,
) -> str:
    """Bangun pita ringkasan HTML bruto setahun dan potongan Jan-Nov untuk Tab Desember."""
    bruto_v = float(bruto_tahunan or 0)
    jannov_v = float(dipotong_jan_nov or 0)
    bln = int(bulan_kerja or 12)
    return (
        "<div class='pajakai-readout'>"
        f"<span>Bruto Setahun: <strong>{format_idr(bruto_v)}</strong> ({bln} bln)</span>"
        f"<span>Dipotong Jan–Nov: <strong>{format_idr(jannov_v)}</strong></span>"
        "</div>"
    )


def _build_reasoning_summary(
    step_lines: list[str],
    *,
    intent: str | None,
    sql_queries: list[str],
    fx_info: Any,
    calc_res: dict[str, Any] | None,
    audit: Any,
) -> str:
    """Susun isi panel accordion transparan setelah giliran LangGraph selesai."""
    blocks: list[str] = []
    if step_lines:
        blocks.append("**Tahapan Eksekusi Agen:**\n" + "\n".join(step_lines))
    if intent:
        blocks.append(f"**Klasifikasi Niat (`router_node`):** `{intent}`")
    if fx_info is not None and getattr(fx_info, "success", False):
        blocks.append(
            f"**Kurs Frankfurter API:** `1 {fx_info.base_currency} = "
            f"{format_idr(fx_info.exchange_rate or 0)}` (tanggal `{fx_info.rate_date}`) "
            f"→ **{format_idr(fx_info.amount_idr or 0)}**"
        )
    if sql_queries:
        formatted_sql = "\n".join(f"- `{q}`" for q in sql_queries)
        blocks.append(f"**Kueri SQLite Tervalidasi (`sqlglot`):**\n{formatted_sql}")
    if isinstance(calc_res, dict) and calc_res.get("calc_type"):
        cal_info = calc_res.get("periode_kalender")
        if isinstance(cal_info, dict) and cal_info.get("hari_kerja_efektif") is not None:
            rincian_wk = cal_info.get("rincian_akhir_pekan") or {}
            wk_str = ", ".join(f"{v} {k}" for k, v in rincian_wk.items()) or "tanpa akhir pekan"
            blocks.append(
                "**Kalender Hari Kerja (`Python calendar`):** "
                f"{cal_info.get('nama_bulan')} {cal_info.get('tahun')} "
                f"({cal_info.get('hari_kerja_per_minggu')} hr/mgg · {wk_str}) → "
                f"**{cal_info.get('hari_kerja_efektif')} hari kerja efektif**"
            )
        ctype = calc_res["calc_type"]
        if ctype == "ter_monthly":
            blocks.append(
                "**Output Kalkulator Python (`Decimal`):** "
                f"TER Kategori `{calc_res['kategori_ter']}` (`{calc_res['tarif_ter_persen']}%`) → "
                f"PPh 21 = **{format_idr(calc_res['pph21_bulanan'])}**"
            )
        elif ctype == "ter_daily":
            blocks.append(
                "**Output Kalkulator Python (`Decimal`):** "
                f"Pegawai Tidak Tetap ({calc_res['skema_tarif']}, "
                f"{calc_res['jumlah_hari_kerja']} hr) → PPh 21 = "
                f"**{format_idr(calc_res['pph21_per_hari'])}/hr** "
                f"(Total **{format_idr(calc_res['pph21_total'])}**)"
            )
        elif ctype == "bukan_pegawai":
            daily_detail = (
                f"{calc_res['jumlah_hari_kerja']} hr × "
                f"{format_idr(calc_res['tarif_per_hari'])}/hr = "
                f"{format_idr(calc_res['penghasilan_bruto'])}, "
                if calc_res.get("tarif_per_hari") is not None
                and calc_res.get("jumlah_hari_kerja") is not None
                else ""
            )
            blocks.append(
                "**Output Kalkulator Python (`Decimal`):** "
                f"Bukan Pegawai / Freelancer ({daily_detail}"
                f"DPP 50% = {format_idr(calc_res['dpp_50_persen'])}) "
                f"→ PPh 21 = **{format_idr(calc_res['pph21_terutang'])}** "
                f"(efektif `{calc_res['tarif_efektif_persen']}%`)"
            )
        elif ctype == "december_reconciliation":
            blocks.append(
                "**Output Kalkulator Python (`Decimal`):** "
                f"PKP `{format_idr(calc_res['pkp_tahunan'])}` → PPh Desember = "
                f"**{format_idr(calc_res['pph21_desember'])}** "
                f"(`{calc_res['status_rekonsiliasi']}`)"
            )
        elif ctype == "dtp_2026":
            verdict = "LAYAK DTP 2026" if calc_res.get("is_eligible_dtp") else "TIDAK LAYAK DTP"
            blocks.append(
                f"**Output Kalkulator Python (`Decimal`):** Status **{verdict}** | "
                f"DTP Pemerintah = **{format_idr(calc_res['pph21_ditanggung_pemerintah'])}**"
            )
    if audit is not None:
        approved = getattr(audit, "is_approved", True)
        badge = "Disetujui Auditor" if approved else "Direvisi Maksimum"
        blocks.append(f"**Audit Refleksi (`reflector_node`):** `{badge}`")

    return "\n\n".join(blocks) if blocks else "Diproses langsung oleh guardrail deterministik."


def _save_byok_session(
    google_key: str,
    groq_key: str,
) -> tuple[dict[str, str], str, str, str]:
    """Simpan kunci BYOK hanya di memori gr.State sesi tab dan beri umpan balik format."""
    has_raw_input = bool((google_key or "").strip() or (groq_key or "").strip())
    overrides = build_api_key_overrides(google_key, groq_key) or {}
    if not overrides:
        if has_raw_input:
            return (
                {},
                "",
                "",
                "⚠️ Format API key tidak valid (Google harus berawalan `AIza...`, Groq "
                "berawalan `gsk_...`). Mode standar demo server tetap aktif.",
            )
        return (
            {},
            "",
            "",
            "ℹ️ Mode standar aktif (kuota demo server: maks 15 permintaan/jam).",
        )
    providers = ", ".join(sorted(overrides.keys()))
    return (
        overrides,
        "",
        "",
        f"✅ Kunci BYOK aktif di memori sesi (`{providers}`). Tidak disimpan ke disk/log.",
    )


def _clear_byok_session() -> tuple[dict[str, str], str, str, str]:
    return (
        {},
        "",
        "",
        "🔒 Kunci BYOK telah dihapus dari memori sesi. Kembali ke mode demo server.",
    )


def _reset_chat_session() -> tuple[list[Any], str, str]:
    new_tid = str(uuid.uuid4())
    return [], new_tid, f"**Sesi Aktif:** `{new_tid[:8]}...`"


def _build_history_panel_updates(
    sessions: Any,
    active_tid: str | None,
    query: str = "",
) -> tuple[Any, Any, Any]:
    """Hasilkan update konsisten untuk gr.Radio riwayat, teks kosong, dan baris aksi."""
    all_sessions = normalize_sessions(sessions)
    choices = build_history_radio_choices(all_sessions, query)
    valid_ids = {tid for _, tid in choices}
    selected = active_tid if active_tid in valid_ids else None

    if not all_sessions:
        empty_html = (
            "<div class='pajakai-history-empty'>"
            "Belum ada riwayat tersimpan. Mulai percakapan untuk menyimpan otomatis "
            "secara privat di browser ini."
            "</div>"
        )
        return (
            gr.update(choices=[], value=None, visible=False),
            gr.update(value=empty_html, visible=True),
            gr.update(visible=False),
        )

    if not choices:
        empty_html = (
            "<div class='pajakai-history-empty'>"
            "Tidak ada riwayat yang cocok dengan kata kunci pencarian Anda."
            "</div>"
        )
        return (
            gr.update(choices=[], value=None, visible=False),
            gr.update(value=empty_html, visible=True),
            gr.update(visible=True),
        )

    return (
        gr.update(choices=choices, value=selected, visible=True),
        gr.update(visible=False),
        gr.update(visible=True),
    )


def _start_new_chat_with_history() -> tuple[Any, list[Any], str, str, Any]:
    """Mulai percakapan baru di Tab 1 tanpa menghapus riwayat sesi sebelumnya."""
    empty_hist, new_tid, sess_lbl = _reset_chat_session()
    return gr.Tabs(selected="tab_chat"), empty_hist, new_tid, sess_lbl, gr.update(value=None)


def _restore_formatted_messages(session: dict[str, Any]) -> list[gr.ChatMessage]:
    """Pulihkan pesan dari entri riwayat dan normalisasi ulang Markdown/LaTeX balasan asisten."""
    restored = deserialize_chat_messages(session.get("messages", []))
    for msg in restored:
        if msg.role == "assistant" and not msg.metadata and isinstance(msg.content, str):
            msg.content = format_markdown_for_ui(msg.content)
    return restored


def _select_history_session(
    selected_tid: str | None,
    sessions: Any,
) -> tuple[Any, list[Any], str, str]:
    """Pulihkan percakapan lama + thread_id LangGraph saat item riwayat diklik."""
    sess = get_session_by_id(sessions, selected_tid)
    if not sess:
        return (
            gr.Tabs(selected="tab_chat"),
            [],
            str(uuid.uuid4()),
            "**Sesi Aktif:** Sesi baru",
        )
    restored = _restore_formatted_messages(sess)
    tid = str(sess["thread_id"])
    title = _safe_title_label(sess.get("title"))
    return (
        gr.Tabs(selected="tab_chat"),
        restored,
        tid,
        f"**Sesi Aktif:** `{tid[:8]}...` · {title}",
    )


def _delete_active_session(
    active_tid: str,
    selected_radio_tid: str | None,
    sessions: Any,
    query: str,
) -> tuple[list[dict[str, Any]], list[Any], str, str, Any, Any, Any]:
    """Hapus sesi yang sedang aktif/dipilih lalu muat sesi tersisa teratas bila ada."""
    target_tid = selected_radio_tid or active_tid
    remaining = delete_session(sessions, target_tid)
    if remaining:
        nxt = remaining[0]
        next_tid = str(nxt["thread_id"])
        next_msgs = _restore_formatted_messages(nxt)
        next_lbl = f"**Sesi Aktif:** `{next_tid[:8]}...` · {_safe_title_label(nxt.get('title'))}"
    else:
        next_msgs, next_tid, next_lbl = _reset_chat_session()

    radio_upd, empty_upd, actions_upd = _build_history_panel_updates(
        remaining, next_tid if remaining else None, query
    )
    return remaining, next_msgs, next_tid, next_lbl, radio_upd, empty_upd, actions_upd


async def _purge_session_threads(graph: Any, thread_ids: list[str]) -> int:
    """Hapus maksimal MAX_SAVED_SESSIONS+1 thread_id unik pada checkpointer Neon/SQLite."""
    unique_ids: list[str] = []
    for raw_tid in thread_ids:
        tid = str(raw_tid or "").strip()
        if tid and tid not in unique_ids:
            unique_ids.append(tid)
        if len(unique_ids) >= MAX_SAVED_SESSIONS + 1:
            break

    deleted = 0
    for tid in unique_ids:
        if await delete_thread_checkpoint(graph, tid):
            deleted += 1
    return deleted


def _clear_all_history_sessions() -> tuple[
    list[dict[str, Any]],
    list[Any],
    str,
    str,
    Any,
    Any,
    Any,
]:
    """Bersihkan seluruh riwayat percakapan browser dan mulai sesi baru bersih."""
    cleared = clear_all_sessions()
    empty_msgs, new_tid, sess_lbl = _reset_chat_session()
    radio_upd, empty_upd, actions_upd = _build_history_panel_updates(cleared, None, "")
    return cleared, empty_msgs, new_tid, sess_lbl, radio_upd, empty_upd, actions_upd


def _run_quick_ter(gaji_bruto: float, thr: float, status_ptkp: str) -> tuple[str, dict[str, Any]]:
    res = hitung_pph21_ter(
        gaji_bruto=float(gaji_bruto or 0),
        status_ptkp=status_ptkp,
        tunjangan_atau_thr=float(thr or 0),
    )
    if res.get("status") != "ok":
        return render_validation_error_html(str(res.get("message", "Input tidak valid."))), res
    return render_ter_slip_html(res), res


def _run_quick_ter_panel(
    gaji_bruto: float,
    thr: float,
    status_ptkp: str,
) -> tuple[str, str, dict[str, Any]]:
    slip_html, res = _run_quick_ter(gaji_bruto, thr, status_ptkp)
    return _format_ter_readout(gaji_bruto, thr), slip_html, res


def _run_quick_dtp(
    gaji_tetap: float,
    thr: float,
    status_ptkp: str,
    kode_klu: str,
) -> tuple[str, dict[str, Any]]:
    """Jalankan kalkulator cepat kelayakan DTP 2026 dan kembalikan HTML Slip + JSON."""
    res = cek_kelayakan_dtp_2026(
        penghasilan_bruto_tetap=float(gaji_tetap or 0),
        status_ptkp=status_ptkp,
        kode_klu=(kode_klu or "").strip(),
        penghasilan_tidak_teratur=float(thr or 0),
    )
    if res.get("status") != "ok":
        return render_validation_error_html(str(res.get("message", "Input tidak valid."))), res
    return render_dtp_slip_html(res), res


def _run_quick_dtp_panel(
    gaji_tetap: float,
    thr: float,
    status_ptkp: str,
    kode_klu: str,
) -> tuple[str, str, dict[str, Any]]:
    slip_html, res = _run_quick_dtp(gaji_tetap, thr, status_ptkp, kode_klu)
    return _format_dtp_readout(gaji_tetap, thr, kode_klu), slip_html, res


def _run_quick_december(
    bruto_tahunan: float,
    status_ptkp: str,
    dipotong_jan_nov: float,
    iuran_pensiun: float,
    zakat_tahunan: float,
    bulan_kerja: int,
) -> tuple[str, dict[str, Any]]:
    """Jalankan kalkulator cepat Rekonsiliasi Desember dan kembalikan HTML Slip + JSON."""
    res = hitung_rekonsiliasi_desember(
        bruto_tahunan=round(bruto_tahunan or 0),
        status_ptkp=status_ptkp,
        total_pph21_dipotong_jan_nov=round(dipotong_jan_nov or 0),
        iuran_pensiun_tahunan=round(iuran_pensiun or 0),
        zakat_tahunan=round(zakat_tahunan or 0),
        jumlah_bulan_bekerja=int(bulan_kerja or 12),
    )
    if res.get("status") != "ok":
        return render_validation_error_html(str(res.get("message", "Input tidak valid."))), res
    return render_december_slip_html(res), res


def _run_quick_december_panel(
    bruto_tahunan: float,
    status_ptkp: str,
    dipotong_jan_nov: float,
    iuran_pensiun: float,
    zakat_tahunan: float,
    bulan_kerja: int,
) -> tuple[str, str, dict[str, Any]]:
    """Perbarui pita readout, kartu Slip Desember, dan payload JSON Tab Rekonsiliasi."""
    slip_html, res = _run_quick_december(
        bruto_tahunan,
        status_ptkp,
        dipotong_jan_nov,
        iuran_pensiun,
        zakat_tahunan,
        bulan_kerja,
    )
    return _format_dec_readout(bruto_tahunan, dipotong_jan_nov, bulan_kerja), slip_html, res


def _format_flex_readout(
    mode: str,
    bruto: float,
    jumlah_hari: int,
    biaya_pengurang: float,
    *,
    cal_info: dict[str, Any] | None = None,
) -> str:
    """Bangun pita ringkasan HTML untuk Sub-Tab 4 (Pegawai Tidak Tetap & Bukan Pegawai)."""
    bruto_v = float(bruto or 0)
    hari_v = int(cal_info["hari_kerja_efektif"]) if cal_info else max(1, int(jumlah_hari or 1))
    cal_tag = (
        f" · Kalender {html.escape(str(cal_info['nama_bulan']))} {int(cal_info['tahun'])}: "
        f"<strong>{hari_v} hari kerja</strong>"
        if cal_info
        else ""
    )
    if mode == "bukan_pegawai":
        biaya_v = float(biaya_pengurang or 0)
        if cal_info:
            return (
                "<div class='pajakai-readout'>"
                f"<span>Tarif Harian: <strong>{format_idr(bruto_v)}/hr</strong>{cal_tag}</span>"
                f"<span>Total Bruto: <strong>{format_idr(bruto_v * hari_v)}</strong></span>"
                "</div>"
            )
        return (
            "<div class='pajakai-readout'>"
            f"<span>Imbalan Bruto: <strong>{format_idr(bruto_v)}</strong> · "
            f"Pengurang Jasa: <strong>{format_idr(biaya_v)}</strong></span>"
            "<span>Skema: <strong>50% × Pasal 17 (Tanpa PTKP)</strong></span>"
            "</div>"
        )
    if mode == "borongan":
        avg_v = bruto_v / max(1, hari_v)
        return (
            "<div class='pajakai-readout'>"
            f"<span>Total Borongan: <strong>{format_idr(bruto_v)}</strong> ({hari_v} hari)</span>"
            f"<span>Rata-Rata: <strong>{format_idr(avg_v)}/hari</strong></span>"
            "</div>"
        )
    return (
        "<div class='pajakai-readout'>"
        f"<span>Upah Harian: <strong>{format_idr(bruto_v)}/hari</strong> ({hari_v} hari)"
        f"{cal_tag}</span>"
        f"<span>Total Bruto: <strong>{format_idr(bruto_v * hari_v)}</strong></span>"
        "</div>"
    )


def _run_quick_flex_panel(
    mode: str,
    bruto: float,
    jumlah_hari: int,
    biaya_pengurang: float,
    is_katering: bool,
    use_calendar: bool = False,
    bulan: int = 11,
    tahun: int = 2026,
    hari_per_minggu: int = 5,
    potong_libur: bool = False,
) -> tuple[str, str, dict[str, Any], Any, Any, Any, Any]:
    """Jalankan kalkulator cepat Pegawai Tidak Tetap / Bukan Pegawai ($0 LLM) & atur visibilitas."""
    is_bp = mode == "bukan_pegawai"
    cal_enabled = bool(use_calendar and mode != "borongan")
    hari_val = int(jumlah_hari) if jumlah_hari is not None else 1
    bln_val = int(bulan or 11) if cal_enabled else 0
    thn_val = int(tahun or 2026) if cal_enabled else 0
    hpm_val = int(hari_per_minggu or 5)

    if is_bp:
        res = hitung_pph21_bukan_pegawai(
            penghasilan_bruto=float(bruto or 0),
            biaya_pengurang_jasa=float(biaya_pengurang or 0),
            is_jasa_katering=bool(is_katering),
            is_tarif_per_hari=cal_enabled,
            jumlah_hari_kerja=hari_val,
            periode_bulan=bln_val,
            periode_tahun=thn_val,
            hari_kerja_per_minggu=hpm_val,
            potong_libur_nasional=bool(potong_libur),
        )
        slip_html = (
            render_bukan_pegawai_slip_html(res)
            if res.get("status") == "ok"
            else render_validation_error_html(str(res.get("message", "Input tidak valid.")))
        )
    else:
        res = hitung_pph21_pegawai_tidak_tetap(
            penghasilan_bruto=float(bruto or 0),
            jumlah_hari_kerja=hari_val,
            is_upah_per_hari=(mode == "harian"),
            periode_bulan=bln_val,
            periode_tahun=thn_val,
            hari_kerja_per_minggu=hpm_val,
            potong_libur_nasional=bool(potong_libur),
        )
        slip_html = (
            render_ter_daily_slip_html(res)
            if res.get("status") == "ok"
            else render_validation_error_html(str(res.get("message", "Input tidak valid.")))
        )
    raw_cal = res.get("periode_kalender")
    cal_dict = raw_cal if isinstance(raw_cal, dict) else None
    readout = _format_flex_readout(mode, bruto, hari_val, biaya_pengurang, cal_info=cal_dict)
    return (
        readout,
        slip_html,
        res,
        gr.update(visible=(not is_bp) and (not cal_enabled)),
        gr.update(visible=is_bp),
        gr.update(visible=is_bp),
        gr.update(visible=cal_enabled),
    )


def _apply_flex_preset(
    mode: str,
    nominal: int,
    hari: int,
    biaya: int,
    katering: bool,
    use_cal: bool,
    bulan: int,
    tahun: int,
    hr_mgg: int,
) -> tuple[str, int, int, int, bool, bool, int, int, int]:
    """Terapkan kombinasi preset cepat untuk Sub-Tab 4 (Tidak Tetap & Freelancer)."""
    return mode, nominal, hari, biaya, katering, use_cal, bulan, tahun, hr_mgg


def _build_flex_handoff_prompt(
    mode: str,
    bruto: float,
    jumlah_hari: int,
    biaya_pengurang: float,
    is_katering: bool,
    use_calendar: bool = False,
    bulan: int = 11,
    tahun: int = 2026,
    hari_per_minggu: int = 5,
    potong_libur: bool = False,
) -> str:
    """Susun prompt handoff 1-klik dari Sub-Tab 4 (Tidak Tetap & Freelancer) ke Tab AI Chat."""
    bruto_s = format_idr(float(bruto or 0))
    hari_v = max(1, int(jumlah_hari or 1))
    bulan_map = {v: k.split(" (")[0] for k, v in CALENDAR_MONTH_CHOICES}
    bulan_nama = bulan_map.get(int(bulan or 11), "November")
    cal_clause = (
        f" dalam sehari, {int(hari_per_minggu or 5)} hari kerja dalam seminggu untuk bulan "
        f"{bulan_nama} {int(tahun or 2026)}"
        + (" (potong tanggal merah libur nasional)" if potong_libur else "")
    )
    if mode == "bukan_pegawai":
        if use_calendar:
            return (
                f"Saya seorang freelancer dengan tarif {bruto_s}{cal_clause}. "
                "Berapa gaji bulanan bersih dan potongan PPh 21 saya beserta dasar hukumnya?"
            )
        extra = (
            " untuk jasa katering"
            if is_katering
            else (
                f" dengan biaya tenaga kerja/material dipisahkan kontrak "
                f"{format_idr(float(biaya_pengurang or 0))}"
                if float(biaya_pengurang or 0) > 0
                else ""
            )
        )
        return (
            f"Saya Bukan Pegawai (freelancer pemberi jasa) menerima imbalan bruto {bruto_s}"
            f"{extra}. Tolong hitung potongan PPh 21 dan jelaskan dasar pasal PMK 168/2023-nya."
        )
    if mode == "borongan":
        return (
            f"Saya Pegawai Tidak Tetap menerima upah borongan sebesar {bruto_s} untuk "
            f"{hari_v} hari kerja. Tolong hitung PPh 21 dan jelaskan dasar hukumnya."
        )
    if use_calendar:
        return (
            f"Saya Pegawai Tidak Tetap (pekerja harian) menerima upah {bruto_s}{cal_clause}. "
            "Berapa gaji bulanan bersih dan potongan PPh 21 saya beserta dasar hukumnya?"
        )
    hari_part = f" selama {hari_v} hari kerja" if hari_v > 1 else ""
    return (
        f"Saya Pegawai Tidak Tetap (pekerja harian) menerima upah harian sebesar {bruto_s} "
        f"per hari{hari_part}. Tolong hitung PPh 21 dan jelaskan dasar hukum PP 58/2023 & "
        "PMK 168/2023-nya."
    )


def _handoff_flex_to_chat(
    mode: str,
    bruto: float,
    jumlah_hari: int,
    biaya_pengurang: float,
    is_katering: bool,
    use_calendar: bool = False,
    bulan: int = 11,
    tahun: int = 2026,
    hari_per_minggu: int = 5,
    potong_libur: bool = False,
) -> tuple[Any, str]:
    """Pindahkan fokus ke Tab Chat dengan prompt Pegawai Tidak Tetap / Freelancer terisi."""
    return gr.Tabs(selected="tab_chat"), _build_flex_handoff_prompt(
        mode,
        bruto,
        jumlah_hari,
        biaya_pengurang,
        is_katering,
        use_calendar=use_calendar,
        bulan=bulan,
        tahun=tahun,
        hari_per_minggu=hari_per_minggu,
        potong_libur=potong_libur,
    )


def _search_klu_table(keyword: str) -> list[list[Any]]:
    """Cari baris direktori 133 kode KLU PMK 105/2025 di SQLite berdasarkan kata kunci."""
    kw = (keyword or "").strip()
    if not kw:
        sql_res = execute_safe_sql(
            "SELECT kode_klu, nama_sektor, deskripsi_klu FROM klu_dtp_2026 "
            "ORDER BY kode_klu ASC LIMIT 20"
        )
    else:
        sql_res = execute_safe_sql(
            "SELECT kode_klu, nama_sektor, deskripsi_klu FROM klu_dtp_2026 "
            "WHERE kode_klu LIKE :p OR nama_sektor LIKE :p OR deskripsi_klu LIKE :p "
            "ORDER BY kode_klu ASC LIMIT 30",
            params={"p": f"%{kw}%"},
        )
    return [[r["kode_klu"], r["nama_sektor"], r["deskripsi_klu"]] for r in sql_res["rows"]]


def _pick_klu_from_table(evt: gr.SelectData) -> str:
    """Ambil kode KLU 5 digit dari baris yang diklik pengguna pada tabel direktori."""
    if evt.row_value and len(evt.row_value) > 0:
        return str(evt.row_value[0]).strip()
    return str(evt.value or "").strip()


def _extract_starter_prompt(evt: gr.SelectData) -> str:
    """Ambil teks prompt penuh saat pengguna mengklik kartu starter pada gr.Chatbot."""
    val = evt.value
    if isinstance(val, dict):
        return str(val.get("text") or val.get("display_text") or "")
    return str(val or "")


def _set_preset_amount(amount: int) -> int:
    return amount


def _build_ter_handoff_prompt(gaji_bruto: float, thr: float, status_ptkp: str) -> str:
    gaji_s = format_idr(float(gaji_bruto or 0))
    thr_v = float(thr or 0)
    thr_part = f" dan THR/bonus {format_idr(thr_v)}" if thr_v > 0 else ""
    return (
        f"Tolong jelaskan rincian perhitungan PPh 21 bulanan (TER) dan dasar pasal resminya "
        f"untuk gaji bruto {gaji_s}{thr_part} dengan status PTKP {status_ptkp}."
    )


def _build_dtp_handoff_prompt(
    gaji_tetap: float,
    thr: float,
    status_ptkp: str,
    kode_klu: str,
) -> str:
    """Susun prompt handoff 1-klik dari Tab DTP 2026 ke Tab Konsultasi AI."""
    gaji_s = format_idr(float(gaji_tetap or 0))
    thr_v = float(thr or 0)
    thr_part = f" ditambah THR {format_idr(thr_v)}" if thr_v > 0 else ""
    klu = (kode_klu or "").strip() or "13111"
    return (
        f"Saya bekerja di perusahaan dengan kode KLU {klu}, gaji bruto tetap {gaji_s}/bulan"
        f"{thr_part}, status PTKP {status_ptkp}. Tolong jelaskan kelayakan insentif PPh 21 "
        f"DTP 2026 serta dasar pasal PMK 105/2025-nya."
    )


def _build_dec_handoff_prompt(
    bruto_tahunan: float,
    status_ptkp: str,
    dipotong_jan_nov: float,
    iuran_pensiun: float,
    zakat_tahunan: float,
    bulan_kerja: int,
) -> str:
    """Susun prompt handoff 1-klik dari Tab Rekonsiliasi Desember ke Tab Konsultasi AI."""
    bruto_s = format_idr(float(bruto_tahunan or 0))
    jannov_s = format_idr(float(dipotong_jan_nov or 0))
    pensiun_s = format_idr(float(iuran_pensiun or 0))
    zakat_v = float(zakat_tahunan or 0)
    zakat_part = f", zakat wajib {format_idr(zakat_v)}" if zakat_v > 0 else ""
    return (
        f"Tolong jelaskan langkah rekonsiliasi PPh 21 Masa Pajak Desember beserta dasar pasal "
        f"resminya untuk penghasilan bruto setahun {bruto_s}, bekerja {int(bulan_kerja or 12)} "
        f"bulan, status PTKP {status_ptkp}, iuran pensiun setahun {pensiun_s}{zakat_part}, "
        f"dan total PPh 21 sudah dipotong Jan–Nov sebesar {jannov_s}."
    )


def _handoff_ter_to_chat(
    gaji_bruto: float,
    thr: float,
    status_ptkp: str,
) -> tuple[Any, str]:
    """Pindahkan fokus ke Tab Chat dengan prompt simulasi TER yang telah terisi."""
    return gr.Tabs(selected="tab_chat"), _build_ter_handoff_prompt(gaji_bruto, thr, status_ptkp)


def _handoff_dtp_to_chat(
    gaji_tetap: float,
    thr: float,
    status_ptkp: str,
    kode_klu: str,
) -> tuple[Any, str]:
    """Pindahkan fokus ke Tab Chat dengan prompt cek kelayakan DTP 2026 yang telah terisi."""
    return gr.Tabs(selected="tab_chat"), _build_dtp_handoff_prompt(
        gaji_tetap, thr, status_ptkp, kode_klu
    )


def _handoff_dec_to_chat(
    bruto_tahunan: float,
    status_ptkp: str,
    dipotong_jan_nov: float,
    iuran_pensiun: float,
    zakat_tahunan: float,
    bulan_kerja: int,
) -> tuple[Any, str]:
    """Pindahkan fokus ke Tab Chat dengan prompt rekonsiliasi Desember yang telah terisi."""
    return gr.Tabs(selected="tab_chat"), _build_dec_handoff_prompt(
        bruto_tahunan,
        status_ptkp,
        dipotong_jan_nov,
        iuran_pensiun,
        zakat_tahunan,
        bulan_kerja,
    )


def create_gradio_blocks(
    *,
    graph_getter: Callable[[], Any],
    rate_limiter: SlidingWindowRateLimiter,
    global_limiter: GlobalBudgetRateLimiter | None = None,
    enable_queue: bool = True,
) -> gr.Blocks:
    """Bangun aplikasi Gradio 6.32 modern dengan Sidebar, Chat AI, Kalkulator Live, & MCP."""
    settings = get_settings()

    # Pra-hitung tampilan awal Tab 2 agar langsung hidup & informatif saat dibuka (< 5 ms)
    init_ter_readout, init_ter_slip, init_ter_json = _run_quick_ter_panel(
        10_000_000, 0, "TK/0"
    )
    init_dtp_readout, init_dtp_slip, init_dtp_json = _run_quick_dtp_panel(
        8_500_000, 0, "TK/0", "13111"
    )
    init_dec_readout, init_dec_slip, init_dec_json = _run_quick_december_panel(
        240_000_000, "K/1", 17_600_000, 3_600_000, 0, 12
    )
    init_flex_readout, init_flex_slip, init_flex_json, *_ = _run_quick_flex_panel(
        "harian", 210_000, 1, 0, False
    )

    async def _handle_delete_active_session(
        active_tid: str,
        selected_radio_tid: str | None,
        sessions: Any,
        query: str,
    ) -> tuple[list[dict[str, Any]], list[Any], str, str, Any, Any, Any]:
        """Hapus checkpoint server lalu hapus sesi aktif dari riwayat browser pengguna."""
        target_tid = (selected_radio_tid or active_tid or "").strip()
        if target_tid:
            await _purge_session_threads(graph_getter(), [target_tid])
        return _delete_active_session(active_tid, selected_radio_tid, sessions, query)

    async def _handle_clear_all_sessions(
        sessions: Any,
        active_tid: str,
    ) -> tuple[list[dict[str, Any]], list[Any], str, str, Any, Any, Any]:
        """Hapus seluruh checkpoint sesi tersimpan di server lalu kosongkan riwayat browser."""
        tids = [str(s.get("thread_id") or "") for s in normalize_sessions(sessions)]
        if active_tid:
            tids.append(active_tid)
        await _purge_session_threads(graph_getter(), tids)
        return _clear_all_history_sessions()

    async def _chat_stream_handler(
        user_message: str,
        history: list[Any],
        thread_id: str,
        byok_overrides: dict[str, str] | None,
        sessions: list[dict[str, Any]] | None,
        history_query: str,
        request: gr.Request | None = None,
    ) -> AsyncIterator[tuple[str, list[Any], str, str, Any, Any, Any, Any]]:
        """Tangani streaming v2 percakapan chat, rate limiting, & persistensi BrowserState."""
        try:
            clean_input = TaxUserInput(message=user_message).message
        except ValidationError as exc:
            raise gr.Error(
                "Pesan tidak boleh kosong dan maksimal 2.000 karakter."
            ) from exc

        active_overrides = byok_overrides if byok_overrides else None
        quota = (
            settings.byok_rate_limit_per_ip_per_hour
            if active_overrides
            else settings.rate_limit_per_ip_per_hour
        )
        client_ip = extract_client_ip(
            request,
            trust_proxy=settings.trust_proxy_headers,
            trust_proxy_hops=settings.trust_proxy_hops,
        )
        rl_status = rate_limiter.check_and_consume(client_ip, limit=quota)
        if not rl_status.allowed:
            wait_min = max(1, round(rl_status.retry_after_seconds / 60))
            raise gr.Error(
                f"Kuota demo publik ({rl_status.limit} permintaan/jam untuk IP Anda) telah "
                f"tercapai. Silakan coba lagi dalam ~{wait_min} menit, atau buka menu Sidebar "
                "kiri untuk menggunakan API Key sendiri (BYOK)."
            )

        if active_overrides is None and global_limiter is not None:
            global_rl = global_limiter.check_and_consume()
            if not global_rl.allowed:
                wait_min = max(1, round(global_rl.retry_after_seconds / 60))
                raise gr.Error(
                    "Kuota demo publik global server sementara tercapai. "
                    f"Silakan coba lagi dalam ~{wait_min} menit, atau buka menu Sidebar kiri "
                    "untuk menggunakan API Key pribadi Anda (BYOK)."
                )

        active_tid = thread_id or str(uuid.uuid4())
        session_md = (
            f"**Sesi Aktif:** `{active_tid[:8]}...` · "
            f"Sisa kuota: **{rl_status.remaining}/{rl_status.limit}**"
        )
        base_history = list(history or [])
        user_bubble = gr.ChatMessage(role="user", content=clean_input)

        t0 = time.perf_counter()
        step_lines: list[str] = []
        visited_nodes: list[str] = []
        intent_name: str | None = None
        sql_queries: list[str] = []
        fx_info: Any = None
        calc_res: dict[str, Any] | None = None
        audit_obj: Any = None
        final_answer = ""

        pending_step = gr.ChatMessage(
            role="assistant",
            content="Menginisialisasi alur kerja agentic LangGraph...",
            metadata={"title": "🧭 Menganalisis pertanyaan pajak Anda...", "status": "pending"},
        )
        yield (
            "",
            [*base_history, user_bubble, pending_step],
            active_tid,
            session_md,
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
        )

        graph = graph_getter()
        try:
            async for chunk in stream_agent_turn(
                graph,
                clean_input,
                thread_id=active_tid,
                api_key_overrides=active_overrides,
            ):
                ctype = chunk.get("type")
                data = chunk.get("data")
                if ctype == "custom" and isinstance(data, dict):
                    node_lbl = str(data.get("node", "graph"))
                    status_txt = str(data.get("status", "Memproses..."))
                    icon, _ = NODE_DISPLAY_META.get(node_lbl, ("⚙️", node_lbl))
                    line = f"- {format_node_label(node_lbl)} — {status_txt}"
                    if not step_lines or step_lines[-1] != line:
                        step_lines.append(line)
                    live_step = gr.ChatMessage(
                        role="assistant",
                        content="\n".join(step_lines),
                        metadata={"title": f"{icon} {status_txt}", "status": "pending"},
                    )
                    yield (
                        "",
                        [*base_history, user_bubble, live_step],
                        active_tid,
                        session_md,
                        gr.update(),
                        gr.update(),
                        gr.update(),
                        gr.update(),
                    )

                elif ctype == "updates" and isinstance(data, dict):
                    for node_name, upd in data.items():
                        visited_nodes.append(node_name)
                        if not isinstance(upd, dict):
                            continue
                        if upd.get("router_decision") is not None:
                            intent_name = getattr(upd["router_decision"], "intent", intent_name)
                        if upd.get("executed_sql_queries"):
                            for q in upd["executed_sql_queries"]:
                                if q != "__RESET__" and q not in sql_queries:
                                    sql_queries.append(q)
                        if upd.get("fx_rate_info") is not None:
                            fx_info = upd["fx_rate_info"]
                        if upd.get("calculation_result") is not None:
                            calc_res = upd["calculation_result"]
                        if upd.get("reflection_audit") is not None:
                            audit_obj = upd["reflection_audit"]
                        if upd.get("final_answer"):
                            final_answer = str(upd["final_answer"])
        except gr.Error:
            raise
        except Exception as exc:
            logger.warning("Gagal memproses stream chat UI (%s)", type(exc).__name__)
            raise gr.Error(
                "Terjadi gangguan sementara pada layanan AI. "
                "Silakan coba kembali dalam beberapa saat atau periksa API Key BYOK Anda."
            ) from exc

        elapsed = round(time.perf_counter() - t0, 2)
        summary_md = _build_reasoning_summary(
            step_lines,
            intent=intent_name,
            sql_queries=sql_queries,
            fx_info=fx_info,
            calc_res=calc_res,
            audit=audit_obj,
        )
        done_step = gr.ChatMessage(
            role="assistant",
            content=summary_md,
            metadata={
                "title": (
                    f"✅ Selesai diverifikasi ({len(visited_nodes)} tahap · {elapsed:.2f} dtk)"
                ),
                "status": "done",
                "duration": elapsed,
            },
        )
        rendered_answer = format_markdown_for_ui(
            final_answer or "Maaf, tidak ada respons yang dihasilkan."
        )
        answer_bubble = gr.ChatMessage(
            role="assistant",
            content=rendered_answer,
        )
        final_history = [*base_history, user_bubble, done_step, answer_bubble]
        updated_sessions = upsert_session(
            sessions,
            thread_id=active_tid,
            messages=final_history,
            first_user_message=clean_input,
        )
        radio_upd, empty_upd, actions_upd = _build_history_panel_updates(
            updated_sessions,
            active_tid,
            history_query,
        )
        yield (
            "",
            final_history,
            active_tid,
            session_md,
            updated_sessions,
            radio_upd,
            empty_upd,
            actions_upd,
        )

    with gr.Blocks(title="PajakAI Copilot — Simulasi & Verifikasi PPh 21") as demo:
        # Nilai awal statis wajib dipertahankan agar Gradio tidak mengekspor init State ke MCP.
        # secret deterministik memastikan riwayat localStorage tetap terbaca lintas scale-to-zero
        # dan redeploy revisi baru Cloud Run (tidak berganti acak setiap restart proses).
        thread_state = gr.State("")
        byok_state = gr.State({})
        sessions_state = gr.BrowserState(
            [],
            storage_key="pajakai_chat_history_v1",
            secret=settings.browser_state_secret.get_secret_value(),
        )

        # === Sidebar Kiri (Riwayat Chat Per-Browser + BYOK + Integrasi MCP) ===
        with gr.Sidebar(open=True, width=300, position="left"):
            gr.HTML(
                "<div class='pajakai-sidebar-title'>💬 Riwayat &amp; Pengaturan</div>"
                "<div class='pajakai-sidebar-sub'>"
                "Riwayat tersimpan privat di browser Anda dan terhubung ke memori sesi."
                "</div>"
            )
            reset_sidebar_btn = gr.Button("✨ Percakapan Baru", size="sm", variant="primary")

            gr.HTML("<div class='pajakai-history-heading'>🕒 Riwayat Percakapan</div>")
            history_search = gr.Textbox(
                placeholder="🔍 Cari judul atau isi chat...",
                show_label=False,
                container=False,
            )
            history_empty_md = gr.HTML(
                "<div class='pajakai-history-empty'>"
                "Belum ada riwayat tersimpan. Mulai percakapan untuk menyimpan otomatis "
                "secara privat di browser ini."
                "</div>"
            )
            history_radio = gr.Radio(
                choices=[],
                value=None,
                show_label=False,
                container=False,
                visible=False,
                elem_classes=["pajakai-history-list"],
            )
            with gr.Row(visible=False) as history_actions_row:
                delete_session_btn = gr.Button("🗑️ Hapus Sesi", size="sm", variant="secondary")
                clear_all_btn = gr.Button("🧹 Bersihkan", size="sm", variant="secondary")

            session_lbl = gr.Markdown("**Sesi Aktif:** Siap memulai percakapan baru")

            with gr.Accordion("🔑 Gunakan API Key Sendiri (BYOK)", open=False):
                gr.Markdown(
                    "Opsional: gunakan kunci pribadi untuk kuota lebih longgar (**60 req/jam**). "
                    "Kunci **hanya tersimpan di memori tab sesi ini** dan tidak pernah ditulis "
                    "ke disk, database, maupun log."
                )
                google_key_box = gr.Textbox(
                    label="Google AI Studio API Key",
                    type="password",
                    placeholder="AIza...",
                )
                groq_key_box = gr.Textbox(
                    label="Groq API Key (Cadangan)",
                    type="password",
                    placeholder="gsk_...",
                )
                with gr.Row():
                    save_key_btn = gr.Button("Terapkan", size="sm", variant="primary")
                    clear_key_btn = gr.Button("Hapus", size="sm")
                byok_status_md = gr.Markdown(
                    "ℹ️ Mode standar aktif (kuota demo server: maks 15 permintaan/jam)."
                )

            with gr.Accordion("🔌 Integrasi MCP Server & API", open=False):
                gr.Markdown(
                    "Hubungkan **6 Tool Pajak Indonesia** (`hitung_pph21_ter`, "
                    "`hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, "
                    "`hitung_pph21_pegawai_tidak_tetap`, `hitung_pph21_bukan_pegawai`, "
                    "`cari_pasal_pph21`) ke **Cursor** atau **Claude Desktop**:"
                )
                mcp_base_url = (
                    settings.public_base_url
                    if settings.app_env == "production"
                    else "http://127.0.0.1:8000"
                )
                gr.Markdown(
                    f"```json\n{build_mcp_snippet_json(mcp_base_url)}\n```",
                    buttons=["copy"],
                )
                with gr.Row():
                    gr.Button("📄 Swagger /docs", link="/docs", link_target="_blank", size="sm")
                    gr.Button("💚 /health", link="/health", link_target="_blank", size="sm")

            gr.Markdown(
                "---\n"
                "**Cakupan Regulasi Resmi:**\n"
                "- PP 58/2023 (125 TER Bulanan + 2 TER Harian)\n"
                "- PMK 168/2023 (Tetap, Tidak Tetap, & Bukan Pegawai)\n"
                "- PMK 105/2025 (133 KLU DTP 2026)\n"
                "- Frankfurter API (Kurs Referensi ECB)"
            )

        # === Header Ramping + Tombol Chat Baru + Strip Privasi ===
        with gr.Row(elem_classes=["pajakai-hero-row"]):
            with gr.Column(scale=9, min_width=280):
                gr.HTML(HERO_HEADER_HTML)
            with gr.Column(scale=2, min_width=135):
                new_chat_top_btn = gr.Button("✨ Chat Baru", size="sm", variant="secondary")

        gr.HTML(DISCLAIMER_STRIP_HTML)

        # === Navigasi Utama 2 Tab Fokus (100% Lebar Terpusat) ===
        with gr.Tabs(selected="tab_chat", elem_classes=["pajakai-main-tabs"]) as main_tabs:
            # --- TAB 1: KONSULTASI & SIMULASI AI ---
            with gr.Tab("💬 Konsultasi & Simulasi AI", id="tab_chat"):
                chatbot = gr.Chatbot(
                    show_label=False,
                    layout="panel",
                    height="58vh",
                    min_height=460,
                    max_height=760,
                    autoscroll=True,
                    group_consecutive_messages=True,
                    render_markdown=True,
                    line_breaks=True,
                    latex_delimiters=CHATBOT_LATEX_DELIMITERS,
                    buttons=["copy", "copy_all"],
                    placeholder=CHAT_WELCOME_PLACEHOLDER_HTML,
                    examples=CHAT_STARTER_EXAMPLES,
                    elem_classes=["pajakai-chatbot"],
                )
                user_box = gr.Textbox(
                    show_label=False,
                    container=False,
                    lines=1,
                    max_lines=5,
                    autofocus=False,
                    submit_btn=True,
                    stop_btn=True,
                    elem_classes=["pajakai-composer"],
                    placeholder=(
                        "Tanyakan simulasi PPh 21 (gaji tetap, pekerja lepas/harian, freelancer, "
                        "valas USD/SGD, KLU DTP 2026, atau dasar pasal regulasi)..."
                    ),
                )
                gr.HTML(
                    "<div class='pajakai-composer-hint'>"
                    "Tekan <strong>Enter</strong> untuk mengirim · "
                    "Buka ikon <strong>Sidebar kiri</strong> untuk BYOK &amp; MCP · "
                    "Hindari memasukkan NIK/NPWP asli"
                    "</div>"
                )

            # --- TAB 2: KALKULATOR CEPAT ($0 LLM) ---
            with gr.Tab("🧮 Kalkulator Cepat ($0 LLM)", id="tab_calc"):
                gr.Markdown(
                    "Kalkulasi **instan (< 10 ms, $0 token LLM)** berbasis Python `Decimal` "
                    "dan tabel resmi `data/pajak.db`. Hasil berubah otomatis saat input diubah."
                )
                with gr.Tabs():
                    # Sub-Tab 2.1: TER Bulanan
                    with gr.Tab("1. TER Bulanan (PP 58/2023)"), gr.Row(equal_height=False):
                        with gr.Column(scale=5, elem_classes=["pajakai-calc-card"]):
                            gr.HTML(
                                "<div class='pajakai-section-label'>Preset Cepat Gaji</div>"
                            )
                            with gr.Row(elem_classes=["pajakai-preset-row"]):
                                ter_preset_btns: list[tuple[gr.Button, int]] = []
                                for lbl, amt in TER_SALARY_PRESETS:
                                    btn = gr.Button(
                                        lbl,
                                        size="sm",
                                        variant="secondary",
                                        elem_classes=["pajakai-preset-btn"],
                                    )
                                    ter_preset_btns.append((btn, amt))

                            ter_gaji = gr.Number(
                                label="Gaji Bruto Teratur Bulanan (Rp)",
                                info="Nominal Rupiah tanpa titik (mis. 10000000)",
                                value=10_000_000,
                                minimum=0,
                                step=500_000,
                                precision=0,
                            )
                            ter_thr = gr.Number(
                                label="THR / Bonus Bulan Berjalan (Rp)",
                                info="Opsional — diisi 0 bila tidak ada bonus bulan ini",
                                value=0,
                                minimum=0,
                                step=500_000,
                                precision=0,
                            )
                            ter_ptkp = gr.Dropdown(
                                choices=PTKP_DROPDOWN_CHOICES,
                                value="TK/0",
                                label="Status PTKP & Kategori TER",
                                info="Menentukan Kategori TER (A, B, atau C) pada PP 58/2023",
                            )
                            ter_readout = gr.HTML(value=init_ter_readout)
                            ter_btn = gr.Button("Hitung Ulang TER", variant="primary")

                        with gr.Column(scale=6):
                            ter_slip = gr.HTML(value=init_ter_slip)
                            ter_ask_ai_btn = gr.Button(
                                "💬 Tanyakan Rincian & Dasar Hukum ke AI →",
                                variant="secondary",
                                size="sm",
                            )
                            with gr.Accordion(
                                "🔍 Detail JSON Deterministik (Developer)", open=False
                            ):
                                ter_json = gr.JSON(value=init_ter_json)

                    # Sub-Tab 2.2: Cek Kelayakan DTP 2026
                    with gr.Tab("2. Insentif DTP 2026 (PMK 105/2025)"):
                        with gr.Row(equal_height=False):
                            with gr.Column(scale=5, elem_classes=["pajakai-calc-card"]):
                                gr.HTML(
                                    "<div class='pajakai-section-label'>"
                                    "Preset Uji Batas Rp 10 Juta</div>"
                                )
                                with gr.Row(elem_classes=["pajakai-preset-row"]):
                                    dtp_preset_btns: list[tuple[gr.Button, int]] = []
                                    for lbl, amt in DTP_SALARY_PRESETS:
                                        btn = gr.Button(
                                            lbl,
                                            size="sm",
                                            variant="secondary",
                                            elem_classes=["pajakai-preset-btn"],
                                        )
                                        dtp_preset_btns.append((btn, amt))

                                dtp_gaji = gr.Number(
                                    label="Gaji & Tunjangan Tetap Bulanan (Rp)",
                                    info="Syarat DTP 2026: penghasilan bruto tetap ≤ Rp 10.000.000",
                                    value=8_500_000,
                                    minimum=0,
                                    step=500_000,
                                    precision=0,
                                )
                                dtp_thr = gr.Number(
                                    label="THR / Bonus Tidak Teratur (Rp)",
                                    value=0,
                                    minimum=0,
                                    step=500_000,
                                    precision=0,
                                )
                                dtp_ptkp = gr.Dropdown(
                                    choices=PTKP_DROPDOWN_CHOICES,
                                    value="TK/0",
                                    label="Status PTKP & Kategori TER",
                                )
                                dtp_klu = gr.Textbox(
                                    label="Kode KLU 5 Digit Pemberi Kerja",
                                    info="Ketik manual atau klik baris di Direktori KLU di bawah",
                                    value="13111",
                                    placeholder="Mis. 13111 (Tekstil), 55110 (Hotel)",
                                )
                                dtp_readout = gr.HTML(value=init_dtp_readout)
                                dtp_btn = gr.Button(
                                    "Verifikasi Kelayakan DTP 2026",
                                    variant="primary",
                                )

                            with gr.Column(scale=6):
                                dtp_slip = gr.HTML(value=init_dtp_slip)
                                dtp_ask_ai_btn = gr.Button(
                                    "💬 Tanyakan Dasar Hukum PMK 105/2025 ke AI →",
                                    variant="secondary",
                                    size="sm",
                                )
                                with gr.Accordion(
                                    "🔍 Detail JSON Deterministik (Developer)", open=False
                                ):
                                    dtp_json = gr.JSON(value=init_dtp_json)

                        with gr.Accordion(
                            "🏭 Direktori 133 Kode KLU Resmi PMK 105/2025 (Klik Baris untuk Pilih)",
                            open=True,
                        ):
                            klu_search = gr.Textbox(
                                label="Cari Sektor / Jenis Usaha / Kode KLU",
                                placeholder="Ketik hotel, tekstil, alas kaki, furnitur, 55110...",
                            )
                            klu_table = gr.Dataframe(
                                headers=["Kode KLU", "Sektor", "Deskripsi KLU"],
                                value=_search_klu_table(""),
                                interactive=False,
                                wrap=True,
                            )

                    # Sub-Tab 2.3: Rekonsiliasi Desember
                    with gr.Tab("3. Rekonsiliasi Desember (Pasal 17)"), gr.Row(equal_height=False):
                        with gr.Column(scale=5, elem_classes=["pajakai-calc-card"]):
                            dec_bruto = gr.Number(
                                label="Total Penghasilan Bruto Setahun (Rp)",
                                info="Akumulasi gaji, tunjangan, & THR selama setahun",
                                value=240_000_000,
                                minimum=0,
                                step=5_000_000,
                                precision=0,
                            )
                            dec_ptkp = gr.Dropdown(
                                choices=PTKP_DROPDOWN_CHOICES,
                                value="K/1",
                                label="Status PTKP",
                            )
                            dec_jannov = gr.Number(
                                label="Total PPh 21 Dipotong Jan–Nov (Rp)",
                                info="Akumulasi potongan TER pada slip gaji Jan s.d. Nov",
                                value=17_600_000,
                                minimum=0,
                                step=500_000,
                                precision=0,
                            )
                            with gr.Row():
                                dec_pensiun = gr.Number(
                                    label="Iuran Pensiun/THT Setahun (Rp)",
                                    value=3_600_000,
                                    minimum=0,
                                    step=200_000,
                                    precision=0,
                                )
                                dec_zakat = gr.Number(
                                    label="Zakat Wajib Setahun (Rp)",
                                    value=0,
                                    minimum=0,
                                    step=200_000,
                                    precision=0,
                                )
                            dec_bulan = gr.Slider(
                                minimum=1,
                                maximum=12,
                                step=1,
                                value=12,
                                label="Jumlah Bulan Bekerja pada Tahun Pajak",
                                info="Mempengaruhi plafon Biaya Jabatan (maks Rp 500 rb/bulan)",
                            )
                            dec_readout = gr.HTML(value=init_dec_readout)
                            dec_btn = gr.Button(
                                "Hitung Rekonsiliasi Desember",
                                variant="primary",
                            )

                        with gr.Column(scale=6):
                            dec_slip = gr.HTML(value=init_dec_slip)
                            dec_ask_ai_btn = gr.Button(
                                "💬 Tanyakan Penjelasan Rekonsiliasi ke AI →",
                                variant="secondary",
                                size="sm",
                            )
                            with gr.Accordion(
                                "🔍 Detail JSON & Lapisan Pasal 17 (Developer)", open=False
                            ):
                                dec_json = gr.JSON(value=init_dec_json)

                    # Sub-Tab 2.4: Pegawai Tidak Tetap (Pekerja Lepas) & Bukan Pegawai (Freelancer)
                    with gr.Tab("4. Tidak Tetap & Freelancer"), gr.Row(equal_height=False):
                        with gr.Column(scale=5, elem_classes=["pajakai-calc-card"]):
                            gr.HTML(
                                "<div class='pajakai-section-label'>"
                                "Preset Skenario Pekerja Lepas &amp; Freelancer</div>"
                            )
                            with gr.Row(elem_classes=["pajakai-preset-row"]):
                                flex_preset_btns: list[
                                    tuple[gr.Button, str, int, int, int, bool, bool, int, int, int]
                                ] = []
                                for (
                                    lbl,
                                    p_mode,
                                    p_amt,
                                    p_hari,
                                    p_biaya,
                                    p_kat,
                                    p_cal,
                                    p_bln,
                                    p_thn,
                                    p_hpm,
                                ) in FLEX_PRESETS:
                                    btn = gr.Button(
                                        lbl,
                                        size="sm",
                                        variant="secondary",
                                        elem_classes=["pajakai-preset-btn"],
                                    )
                                    flex_preset_btns.append(
                                        (
                                            btn,
                                            p_mode,
                                            p_amt,
                                            p_hari,
                                            p_biaya,
                                            p_kat,
                                            p_cal,
                                            p_bln,
                                            p_thn,
                                            p_hpm,
                                        )
                                    )

                            flex_mode = gr.Radio(
                                choices=FLEX_MODE_CHOICES,
                                value="harian",
                                label="Subjek Pajak & Skema Pembayaran (PMK 168/2023)",
                                info=(
                                    "Pegawai Tidak Tetap memakai TER Harian / Pasal 17; "
                                    "Bukan Pegawai (Freelancer) memakai 50% × Bruto × Pasal 17 "
                                    "(keduanya tanpa PTKP)."
                                ),
                            )
                            flex_bruto = gr.Number(
                                label="Nominal Bruto — Upah/Tarif Harian atau Total Jasa (Rp)",
                                info=(
                                    "Isi nominal per hari (mode Harian / Kalender Bulan) atau "
                                    "total imbalan proyek/borongan"
                                ),
                                value=210_000,
                                minimum=0,
                                step=50_000,
                                precision=0,
                            )
                            flex_hari = gr.Number(
                                label="Jumlah Hari Kerja",
                                info="Total hari kerja (harian) atau pembagi rata-rata borongan",
                                value=1,
                                minimum=1,
                                step=1,
                                precision=0,
                                visible=True,
                            )
                            flex_use_cal = gr.Checkbox(
                                label=(
                                    "📅 Hitung Hari Kerja Bulanan Otomatis dari Kalender Python "
                                    "(untuk tarif per hari)"
                                ),
                                value=False,
                            )
                            with gr.Group(visible=False) as flex_cal_group:
                                with gr.Row():
                                    flex_bulan = gr.Dropdown(
                                        choices=CALENDAR_MONTH_CHOICES,
                                        value=11,
                                        label="Bulan Kalender",
                                    )
                                    flex_tahun = gr.Number(
                                        label="Tahun",
                                        value=2026,
                                        minimum=2024,
                                        maximum=2035,
                                        step=1,
                                        precision=0,
                                    )
                                with gr.Row():
                                    flex_hr_mgg = gr.Dropdown(
                                        choices=WORKDAYS_PER_WEEK_CHOICES,
                                        value=5,
                                        label="Jadwal Hari Kerja / Minggu",
                                    )
                                    flex_potong_libur = gr.Checkbox(
                                        label="Potong Tanggal Merah (SKB 3 Menteri)",
                                        value=False,
                                    )
                            flex_biaya = gr.Number(
                                label="Pengurang Biaya Tenaga Kerja / Material / Pihak Ketiga (Rp)",
                                info=(
                                    "Khusus jasa non-katering jika dipisahkan dalam kontrak & "
                                    "didukung faktur (Pasal 12 ayat (4) huruf b PMK 168/2023)"
                                ),
                                value=0,
                                minimum=0,
                                step=100_000,
                                precision=0,
                                visible=False,
                            )
                            flex_katering = gr.Checkbox(
                                label="Jasa Katering (bruto penuh tanpa pengurang biaya)",
                                value=False,
                                visible=False,
                            )
                            flex_readout = gr.HTML(value=init_flex_readout)
                            flex_btn = gr.Button(
                                "Hitung PPh 21 Tidak Tetap / Freelancer",
                                variant="primary",
                            )

                        with gr.Column(scale=6):
                            flex_slip = gr.HTML(value=init_flex_slip)
                            flex_ask_ai_btn = gr.Button(
                                "💬 Tanyakan Dasar Hukum & Rincian ke AI →",
                                variant="secondary",
                                size="sm",
                            )
                            with gr.Accordion(
                                "🔍 Detail JSON Deterministik (Developer)", open=False
                            ):
                                flex_json = gr.JSON(value=init_flex_json)

        # === Event Bindings (100% Callback Internal UI Bertanda api_visibility="private") ===
        chat_inputs = [
            user_box,
            chatbot,
            thread_state,
            byok_state,
            sessions_state,
            history_search,
        ]
        chat_outputs = [
            user_box,
            chatbot,
            thread_state,
            session_lbl,
            sessions_state,
            history_radio,
            history_empty_md,
            history_actions_row,
        ]

        # Pulihkan riwayat chat tersimpan dari localStorage saat halaman dibuka/di-refresh.
        # Mengikat demo.load DAN sessions_state.change menutup race condition Svelte onMount
        # Gradio 6 agar daftar Sidebar selalu terisi sementara kanvas utama tetap bersih.
        gr.on(
            triggers=[demo.load, sessions_state.change],
            fn=_build_history_panel_updates,
            inputs=[sessions_state, thread_state, history_search],
            outputs=[history_radio, history_empty_md, history_actions_row],
            api_visibility="private",
            queue=False,
        )
        history_search.change(
            fn=_build_history_panel_updates,
            inputs=[sessions_state, thread_state, history_search],
            outputs=[history_radio, history_empty_md, history_actions_row],
            trigger_mode="always_last",
            api_visibility="private",
            queue=False,
        )
        history_radio.input(
            fn=_select_history_session,
            inputs=[history_radio, sessions_state],
            outputs=[main_tabs, chatbot, thread_state, session_lbl],
            api_visibility="private",
            queue=False,
        )
        delete_session_btn.click(
            fn=_handle_delete_active_session,
            inputs=[thread_state, history_radio, sessions_state, history_search],
            outputs=[
                sessions_state,
                chatbot,
                thread_state,
                session_lbl,
                history_radio,
                history_empty_md,
                history_actions_row,
            ],
            api_visibility="private",
        )
        clear_all_btn.click(
            fn=_handle_clear_all_sessions,
            inputs=[sessions_state, thread_state],
            outputs=[
                sessions_state,
                chatbot,
                thread_state,
                session_lbl,
                history_radio,
                history_empty_md,
                history_actions_row,
            ],
            api_visibility="private",
        )

        submit_evt = user_box.submit(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )
        example_evt = chatbot.example_select(
            fn=_extract_starter_prompt,
            inputs=None,
            outputs=user_box,
            api_visibility="private",
        ).then(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )

        # Handoff 1 Klik dari Tab 2 Kalkulator -> Tab 1 AI Chat
        handoff_ter_evt = ter_ask_ai_btn.click(
            fn=_handoff_ter_to_chat,
            inputs=[ter_gaji, ter_thr, ter_ptkp],
            outputs=[main_tabs, user_box],
            api_visibility="private",
        ).then(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )
        handoff_dtp_evt = dtp_ask_ai_btn.click(
            fn=_handoff_dtp_to_chat,
            inputs=[dtp_gaji, dtp_thr, dtp_ptkp, dtp_klu],
            outputs=[main_tabs, user_box],
            api_visibility="private",
        ).then(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )
        handoff_dec_evt = dec_ask_ai_btn.click(
            fn=_handoff_dec_to_chat,
            inputs=[dec_bruto, dec_ptkp, dec_jannov, dec_pensiun, dec_zakat, dec_bulan],
            outputs=[main_tabs, user_box],
            api_visibility="private",
        ).then(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )
        handoff_flex_evt = flex_ask_ai_btn.click(
            fn=_handoff_flex_to_chat,
            inputs=[
                flex_mode,
                flex_bruto,
                flex_hari,
                flex_biaya,
                flex_katering,
                flex_use_cal,
                flex_bulan,
                flex_tahun,
                flex_hr_mgg,
                flex_potong_libur,
            ],
            outputs=[main_tabs, user_box],
            api_visibility="private",
        ).then(
            fn=_chat_stream_handler,
            inputs=chat_inputs,
            outputs=chat_outputs,
            api_visibility="private",
        )

        # Tombol Stop bawaan composer membatalkan seluruh aliran streaming yang sedang berjalan
        user_box.stop(
            fn=None,
            cancels=[
                submit_evt,
                example_evt,
                handoff_ter_evt,
                handoff_dtp_evt,
                handoff_dec_evt,
                handoff_flex_evt,
            ],
            api_visibility="private",
        )

        # Mulai Percakapan Baru (Header + Sidebar, tetap menjaga riwayat lama aman) & BYOK
        new_chat_top_btn.click(
            fn=_start_new_chat_with_history,
            inputs=None,
            outputs=[main_tabs, chatbot, thread_state, session_lbl, history_radio],
            api_visibility="private",
        )
        reset_sidebar_btn.click(
            fn=_start_new_chat_with_history,
            inputs=None,
            outputs=[main_tabs, chatbot, thread_state, session_lbl, history_radio],
            api_visibility="private",
        )
        save_key_btn.click(
            fn=_save_byok_session,
            inputs=[google_key_box, groq_key_box],
            outputs=[byok_state, google_key_box, groq_key_box, byok_status_md],
            api_visibility="private",
        )
        clear_key_btn.click(
            fn=_clear_byok_session,
            inputs=None,
            outputs=[byok_state, google_key_box, groq_key_box, byok_status_md],
            api_visibility="private",
        )

        # Reaktivitas Kalkulator TER Bulanan + Preset Chips
        for btn, amt in ter_preset_btns:
            btn.click(
                fn=partial(_set_preset_amount, amt),
                inputs=None,
                outputs=ter_gaji,
                api_visibility="private",
            )
        ter_inputs = [ter_gaji, ter_thr, ter_ptkp]
        ter_outputs = [ter_readout, ter_slip, ter_json]
        ter_btn.click(
            fn=_run_quick_ter_panel,
            inputs=ter_inputs,
            outputs=ter_outputs,
            api_visibility="private",
        )
        for comp in ter_inputs:
            comp.change(
                fn=_run_quick_ter_panel,
                inputs=ter_inputs,
                outputs=ter_outputs,
                trigger_mode="always_last",
                api_visibility="private",
            )

        # Reaktivitas Kalkulator DTP 2026 + Preset Chips + Direktori KLU Click-to-Pick
        for btn, amt in dtp_preset_btns:
            btn.click(
                fn=partial(_set_preset_amount, amt),
                inputs=None,
                outputs=dtp_gaji,
                api_visibility="private",
            )
        dtp_inputs = [dtp_gaji, dtp_thr, dtp_ptkp, dtp_klu]
        dtp_outputs = [dtp_readout, dtp_slip, dtp_json]
        dtp_btn.click(
            fn=_run_quick_dtp_panel,
            inputs=dtp_inputs,
            outputs=dtp_outputs,
            api_visibility="private",
        )
        for comp in dtp_inputs:
            comp.change(
                fn=_run_quick_dtp_panel,
                inputs=dtp_inputs,
                outputs=dtp_outputs,
                trigger_mode="always_last",
                api_visibility="private",
            )
        klu_search.change(
            fn=_search_klu_table,
            inputs=klu_search,
            outputs=klu_table,
            trigger_mode="always_last",
            api_visibility="private",
        )
        klu_table.select(
            fn=_pick_klu_from_table,
            inputs=None,
            outputs=dtp_klu,
            api_visibility="private",
        )

        # Reaktivitas Kalkulator Rekonsiliasi Desember
        dec_inputs = [dec_bruto, dec_ptkp, dec_jannov, dec_pensiun, dec_zakat, dec_bulan]
        dec_outputs = [dec_readout, dec_slip, dec_json]
        dec_btn.click(
            fn=_run_quick_december_panel,
            inputs=dec_inputs,
            outputs=dec_outputs,
            api_visibility="private",
        )
        for comp in dec_inputs:
            comp.change(
                fn=_run_quick_december_panel,
                inputs=dec_inputs,
                outputs=dec_outputs,
                trigger_mode="always_last",
                api_visibility="private",
            )

        # Reaktivitas Kalkulator Sub-Tab 4: Pegawai Tidak Tetap & Bukan Pegawai (Freelancer)
        for (
            btn,
            p_mode,
            p_amt,
            p_hari,
            p_biaya,
            p_kat,
            p_cal,
            p_bln,
            p_thn,
            p_hpm,
        ) in flex_preset_btns:
            btn.click(
                fn=partial(
                    _apply_flex_preset,
                    p_mode,
                    p_amt,
                    p_hari,
                    p_biaya,
                    p_kat,
                    p_cal,
                    p_bln,
                    p_thn,
                    p_hpm,
                ),
                inputs=None,
                outputs=[
                    flex_mode,
                    flex_bruto,
                    flex_hari,
                    flex_biaya,
                    flex_katering,
                    flex_use_cal,
                    flex_bulan,
                    flex_tahun,
                    flex_hr_mgg,
                ],
                api_visibility="private",
            )
        flex_inputs = [
            flex_mode,
            flex_bruto,
            flex_hari,
            flex_biaya,
            flex_katering,
            flex_use_cal,
            flex_bulan,
            flex_tahun,
            flex_hr_mgg,
            flex_potong_libur,
        ]
        flex_outputs = [
            flex_readout,
            flex_slip,
            flex_json,
            flex_hari,
            flex_biaya,
            flex_katering,
            flex_cal_group,
        ]
        flex_btn.click(
            fn=_run_quick_flex_panel,
            inputs=flex_inputs,
            outputs=flex_outputs,
            api_visibility="private",
        )
        for comp in flex_inputs:
            comp.change(
                fn=_run_quick_flex_panel,
                inputs=flex_inputs,
                outputs=flex_outputs,
                trigger_mode="always_last",
                api_visibility="private",
            )

        # Ekspos TEPAT 6 fungsi pajak Indonesia sebagai Public MCP Server Tools.
        # queue=False mengaktifkan in-process fast path Gradio MCP (tanpa HTTP loopback ke
        # root_url eksternal) sehingga kebal terhadap port-mapping Docker & proxy Cloud Run.
        for mcp_fn in (
            hitung_pph21_ter,
            hitung_rekonsiliasi_desember,
            cek_kelayakan_dtp_2026,
            hitung_pph21_pegawai_tidak_tetap,
            hitung_pph21_bukan_pegawai,
            cari_pasal_pph21,
        ):
            gr.api(
                mcp_fn,
                api_name=mcp_fn.__name__,
                api_visibility="public",
                queue=False,
            )

    if enable_queue:
        demo.queue(
            max_size=settings.gradio_queue_max_size,
            default_concurrency_limit=settings.gradio_concurrency_limit,
        )
    return demo


__all__ = ["EXAMPLE_PROMPTS", "create_gradio_blocks"]
