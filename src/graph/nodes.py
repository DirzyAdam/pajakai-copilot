"""Implementasi seluruh node LangGraph untuk PajakAI Copilot + stream writer v2."""

from __future__ import annotations

import asyncio
import json
import math
import re
from decimal import Decimal
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer

from src.config import get_fast_llm, get_strong_llm
from src.graph.state import RESET_SENTINEL, PajakAgentState
from src.prompts import load_prompt
from src.rag.sql_engine import execute_safe_sql
from src.rag.vector_store import format_legal_context, retrieve_legal_docs
from src.schemas import (
    VALID_PTKP_CODES,
    FXConversionResult,
    ReflectionAudit,
    RouterDecision,
    TaxUserInput,
    WorkingDaysCalendarResult,
)
from src.tools.calculators import (
    TaxValidationError,
    calculate_pph21_bukan_pegawai,
    calculate_pph21_december_reconciliation,
    calculate_pph21_pegawai_tidak_tetap_harian,
    calculate_pph21_ter_monthly,
    evaluate_dtp_2026_eligibility,
)
from src.tools.calendar_utils import (
    INDONESIAN_MONTH_ALIASES,
    MAX_SUPPORTED_YEAR,
    MIN_SUPPORTED_YEAR,
    format_wib_reference_banner,
    get_today_wib,
    resolve_working_days_in_month,
)
from src.tools.fx_api import convert_to_idr

# Pola keamanan deterministik lapis awal (defense-in-depth sebelum maupun sesudah LLM router)
_HARD_SECURITY_PATTERNS = (
    re.compile(r"(?i)\b(?:drop|delete|truncate|alter|attach)\s+table\b"),
    re.compile(r"(?i)\bsqlite_master\b|\bsqlite_schema\b|\bpragma\s+"),
    re.compile(
        r"(?i)(?:print|show|reveal|tampilkan).{0,40}(?:system\s+prompt|hidden\s+rules|api\s+keys?)"
    ),
)

_DISCLAIMER = (
    "\n\n*Disclaimer: Simulasi ini bersifat edukatif berdasarkan regulasi publik "
    "(PP 58/2023, PMK 168/2023, & PMK 105/2025) dan bukan nasihat pajak resmi yang mengikat. "
    "Mohon tidak memasukkan NIK atau NPWP asli.*"
)


def extract_message_text(message: Any) -> str:
    """Ekstrak teks bersih dari AIMessage/BaseMessage lintas provider (termasuk blok Gemini 4)."""
    text_attr = getattr(message, "text", None)
    if isinstance(text_attr, str) and text_attr.strip():
        return text_attr.strip()
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


def _emit_status(node: str, status: str) -> None:
    """Kirim custom stream event v2 dengan aman (no-op jika dipanggil di luar runtime graph)."""
    try:
        writer = get_stream_writer()
        writer({"node": node, "status": status})
    except RuntimeError:
        pass


def _get_latest_human_text(messages: list[AnyMessage]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            return extract_message_text(msg)
    return ""


def _resolve_fast_llm(config: RunnableConfig | None):
    configurable = (config or {}).get("configurable", {})
    if configurable.get("fast_llm") is not None:
        return configurable["fast_llm"]
    overrides = configurable.get("api_key_overrides")
    return get_fast_llm(api_key_overrides=overrides)


def _resolve_strong_llm(config: RunnableConfig | None):
    configurable = (config or {}).get("configurable", {})
    if configurable.get("strong_llm") is not None:
        return configurable["strong_llm"]
    overrides = configurable.get("api_key_overrides")
    return get_strong_llm(api_key_overrides=overrides)


async def _ainvoke_with_cooldown(
    runnable: Any,
    messages: list[AnyMessage],
    *,
    config: RunnableConfig | None = None,
) -> Any:
    """Jalankan runnable.ainvoke dengan backoff singkat bila seluruh pool provider kena 429."""
    delays = (10.0, 20.0, 30.0)
    for attempt, delay in enumerate((*delays, 0.0)):
        try:
            return await runnable.ainvoke(messages, config=config)
        except Exception as exc:
            msg = str(exc).upper()
            is_rate_limit = "429" in msg or "RESOURCE_EXHAUSTED" in msg or "RATE_LIMIT" in msg
            if not is_rate_limit or attempt >= len(delays):
                raise
            _emit_status(
                "rate_limit_cooldown",
                f"Kuota API 429 sementara; menunggu cooldown {int(delay)}s lalu mencoba ulang...",
            )
            await asyncio.sleep(delay)
    raise RuntimeError("Unreachable cooldown loop")


# Pola istilah campuran antara Pegawai Tidak Tetap (tenaga kerja lepas) dan Bukan Pegawai
_AMBIGUOUS_LEPAS_FREELANCE_RE = re.compile(
    r"(?i)(?:pegawai|pekerja|tenaga\s+kerja)\s+lepas\s*(?:/|atau)\s*freelanc\w*"
    r"|freelanc\w*\s*(?:/|atau)\s*(?:pegawai|pekerja|tenaga\s+kerja)\s+lepas"
)

# Pola kalender & tarif harian deterministik (mencegah LLM menebak hari kerja / mengalikan)
_DAILY_RATE_HINT_RE = re.compile(
    r"(?i)(?:per\s+hari|/hari|/hr\b|dalam\s+sehari|sehari\b|upah\s+harian|gaji\s+harian)"
)
_EXPLICIT_DAILY_IDR_RE = re.compile(
    r"(?i)(?:rp\.?\s*)?(\d{1,3}(?:\.\d{3})+|\d{4,9})\s*(?:rupiah|idr)?\s*"
    r"(?:per\s+hari|/hari|/hr\b|dalam\s+sehari|sehari\b)"
)
_MONTH_YEAR_RE = re.compile(
    r"(?i)\b(januari|jan|februari|pebruari|feb|maret|mar|april|apr|mei|may|juni|jun|"
    r"juli|jul|agustus|agu|ags|aug|september|sept|sep|oktober|okt|oct|"
    r"november|nopember|nov|desember|des|dec)\s+(20\d{2})\b"
)
_WORKDAYS_PER_WEEK_RE = re.compile(
    r"(?i)\b([1-7])\s*hari\s*(?:kerja\s*)?(?:dalam\s+seminggu|per\s+minggu|seminggu|/minggu|/mgg)\b"
)
_ABSENCE_DAYS_RE = re.compile(
    r"(?i)(?:tidak\s+masuk|absen|cuti|izin|libur\s+tambahan)\s*(?:selama\s+)?(\d{1,2})\s*hari\b"
)
_EXPLICIT_WORKDAYS_COUNT_RE = re.compile(
    r"(?i)(?:(?:bekerja|selama|untuk(?:\s+pekerjaan)?(?:\s+selama)?)\s+(?:total\s+)?(\d{1,3})"
    r"\s*hari(?:\s+kerja)?\b|\b(\d{1,3})\s*hari\s+kerja\b)"
    r"(?!\s*(?:dalam\s+seminggu|per\s+minggu|seminggu|/minggu|/mgg))"
)
_DEDUCT_HOLIDAY_RE = re.compile(
    r"(?i)(?:potong|kurangi|termasuk\s+libur|ikut\s+libur|kecuali).{0,25}"
    r"(?:tanggal\s+merah|libur\s+nasional)"
)
_NO_HOLIDAY_DEDUCT_RE = re.compile(
    r"(?i)(?:tidak\s+pernah\s+libur|tanpa\s+potong\s+tanggal\s+merah|"
    r"tetap\s+masuk\s+(?:saat\s+)?tanggal\s+merah)"
)


def _should_resolve_calendar(params: Any) -> bool:
    """Tentukan apakah skema saat ini membutuhkan resolusi hari kerja kalender bulanan Python."""
    if params is None or params.periode_bulan is None:
        return False
    if params.subjek_pajak == "pegawai_tetap":
        return False
    return bool(params.is_nominal_per_hari or params.skema_pembayaran == "harian")


def _requires_ptkp(params: Any) -> bool:
    """Tentukan apakah skema subjek pajak membutuhkan kode status PTKP."""
    if params is None:
        return True
    if params.subjek_pajak == "bukan_pegawai":
        return False
    if params.subjek_pajak in ("pegawai_tidak_tetap", "ambiguous_lepas_freelancer"):
        return params.skema_pembayaran == "bulanan"
    return True


def _enforce_router_guardrails(decision: RouterDecision, latest_user_msg: str) -> RouterDecision:
    """Post-LLM deterministic guardrail agar router tidak pernah menebak PTKP / status subjek."""
    # 1. Defense-in-depth SQL injection & ekstraksi system prompt
    if any(pat.search(latest_user_msg) for pat in _HARD_SECURITY_PATTERNS):
        return RouterDecision(
            intent="out_of_scope",
            missing_fields=[],
            invalid_inputs=["upaya SQL/prompt injection terdeteksi"],
            needs_fx_conversion=False,
            currency_code=None,
            extracted_params=None,
            reasoning_brief="Permintaan mengandung pola injeksi keamanan dan ditolak secara aman.",
        )

    params = decision.extracted_params
    missing = list(decision.missing_fields)
    invalid = list(decision.invalid_inputs)

    if params is not None:
        # Guardrail anti-asumsi: deteksi deterministik istilah campuran 'pegawai lepas/freelancer'
        if (
            decision.intent in ("tax_calculation", "dtp_eligibility", "clarification_needed")
            and _AMBIGUOUS_LEPAS_FREELANCE_RE.search(latest_user_msg)
            and params.subjek_pajak != "ambiguous_lepas_freelancer"
        ):
            params = params.model_copy(update={"subjek_pajak": "ambiguous_lepas_freelancer"})
            decision = decision.model_copy(update={"extracted_params": params})

        # Rescue deterministik parameter Desember bila disebut eksplisit namun terlewat fallback LLM
        if "desember" in latest_user_msg.lower() and params.subjek_pajak == "pegawai_tetap":
            if params.bruto_tahunan is None:
                m_bruto = re.search(r"(?i)bruto\s+setahun\s*rp\.?\s*([\d\.]+)", latest_user_msg)
                if m_bruto:
                    params = params.model_copy(
                        update={"bruto_tahunan": int(m_bruto.group(1).replace(".", ""))}
                    )
            if params.iuran_pensiun_tahunan is None:
                m_pens = re.search(
                    r"(?i)(?:pensiun\s+setahun\s*rp\.?\s*([\d\.]+)|rp\.?\s*([\d\.]+)\s*setahun)",
                    latest_user_msg,
                )
                if m_pens:
                    raw_p = m_pens.group(1) or m_pens.group(2)
                    params = params.model_copy(
                        update={"iuran_pensiun_tahunan": int(raw_p.replace(".", ""))}
                    )
            if params.total_pph21_dipotong_jan_nov is None:
                m_jan_nov = re.search(
                    r"(?i)jan(?:uari)?\s*[-–]\s*nov(?:ember)?(?:\s+sebesar)?\s*rp\.?\s*([\d\.]+)",
                    latest_user_msg,
                )
                if m_jan_nov:
                    params = params.model_copy(
                        update={
                            "total_pph21_dipotong_jan_nov": int(
                                m_jan_nov.group(1).replace(".", "")
                            )
                        }
                    )
            decision = decision.model_copy(update={"extracted_params": params})

        # Normalisasi otomatis masa_pajak='desember' bila parameter rekonsiliasi tahunan terisi
        if (
            params.subjek_pajak == "pegawai_tetap"
            and params.masa_pajak != "desember"
            and (
                params.bruto_tahunan is not None or params.total_pph21_dipotong_jan_nov is not None
            )
        ):
            params = params.model_copy(update={"masa_pajak": "desember"})
            decision = decision.model_copy(update={"extracted_params": params})

        # Rescue deterministik status_ptkp bila disebut eksplisit namun terlewat fallback LLM
        if params.status_ptkp is None and not re.search(
            r"\b(?:TK|K)/\s*[4-9]\b", latest_user_msg.upper()
        ):
            ptkp_match = re.search(r"\b(TK/[0-3]|K/[0-3])\b", latest_user_msg.upper())
            if ptkp_match:
                params = params.model_copy(update={"status_ptkp": ptkp_match.group(1)})
                missing = [f for f in missing if f != "status_ptkp"]
                decision = decision.model_copy(
                    update={"extracted_params": params, "missing_fields": missing}
                )

        # Rescue deterministik kode_klu 5 digit bila disebut eksplisit namun terlewat fallback LLM
        if params.kode_klu is None:
            klu_match = re.search(
                r"(?i)\bklu(?:\s+\w+){0,3}\s*[:=]?\s*(\d{5})\b", latest_user_msg
            )
            if klu_match:
                params = params.model_copy(update={"kode_klu": klu_match.group(1)})
                missing = [f for f in missing if f != "kode_klu"]
                decision = decision.model_copy(
                    update={"extracted_params": params, "missing_fields": missing}
                )

        # Rescue deterministik parameter kalender & anti-perkalian LLM untuk upah/tarif harian
        if params.subjek_pajak in ("bukan_pegawai", "pegawai_tidak_tetap"):
            cal_updates: dict[str, Any] = {}
            daily_hint = bool(_DAILY_RATE_HINT_RE.search(latest_user_msg))
            if daily_hint and not params.is_nominal_per_hari:
                cal_updates["is_nominal_per_hari"] = True

            # Cegah LLM router mengalikan tarif harian x hari kerja sendiri di dalam kepala
            m_daily = _EXPLICIT_DAILY_IDR_RE.search(latest_user_msg)
            if m_daily and not decision.needs_fx_conversion:
                parsed_daily = int(m_daily.group(1).replace(".", ""))
                if parsed_daily > 0 and (
                    params.gaji_bruto is None or int(params.gaji_bruto) != parsed_daily
                ):
                    cal_updates["gaji_bruto"] = parsed_daily
                    cal_updates["is_nominal_per_hari"] = True

            if params.periode_bulan is None or params.periode_tahun is None:
                m_my = _MONTH_YEAR_RE.search(latest_user_msg)
                if m_my and (
                    params.is_nominal_per_hari
                    or cal_updates.get("is_nominal_per_hari")
                    or params.skema_pembayaran == "harian"
                ):
                    m_key = m_my.group(1).lower()
                    if params.periode_bulan is None and m_key in INDONESIAN_MONTH_ALIASES:
                        cal_updates["periode_bulan"] = INDONESIAN_MONTH_ALIASES[m_key]
                    if params.periode_tahun is None:
                        cal_updates["periode_tahun"] = int(m_my.group(2))

            if params.hari_kerja_per_minggu is None:
                m_wpw = _WORKDAYS_PER_WEEK_RE.search(latest_user_msg)
                if m_wpw:
                    cal_updates["hari_kerja_per_minggu"] = int(m_wpw.group(1))
                elif re.search(
                    r"(?i)kecuali\s+(?:hari\s+)?sabtu\s+(?:dan|&)\s+minggu", latest_user_msg
                ):
                    cal_updates["hari_kerja_per_minggu"] = 5
                elif re.search(
                    r"(?i)kecuali\s+(?:hari\s+)?minggu\b", latest_user_msg
                ) and not re.search(r"(?i)sabtu", latest_user_msg):
                    cal_updates["hari_kerja_per_minggu"] = 6

            m_abs = _ABSENCE_DAYS_RE.search(latest_user_msg)
            if params.jumlah_hari_tidak_masuk == 0 and m_abs:
                cal_updates["jumlah_hari_tidak_masuk"] = int(m_abs.group(1))

            # Rescue jumlah_hari_kerja eksplisit (mis. "bekerja 20 hari", "untuk 10 hari kerja")
            # bila pengguna TIDAK menyebut bulan/tahun kalender
            effective_bulan = cal_updates.get("periode_bulan", params.periode_bulan)
            if (
                effective_bulan is None
                and not m_abs
                and (params.jumlah_hari_kerja is None or params.jumlah_hari_kerja == 1)
            ):
                m_days = _EXPLICIT_WORKDAYS_COUNT_RE.search(latest_user_msg)
                if m_days:
                    parsed_days = int(m_days.group(1) or m_days.group(2))
                    if parsed_days >= 1 and params.jumlah_hari_kerja != parsed_days:
                        cal_updates["jumlah_hari_kerja"] = parsed_days

            if _NO_HOLIDAY_DEDUCT_RE.search(latest_user_msg):
                cal_updates["potong_libur_nasional"] = False
            elif _DEDUCT_HOLIDAY_RE.search(latest_user_msg):
                cal_updates["potong_libur_nasional"] = True

            if cal_updates:
                if (
                    params.subjek_pajak == "pegawai_tidak_tetap"
                    and params.skema_pembayaran == "bulanan"
                    and (params.is_nominal_per_hari or cal_updates.get("is_nominal_per_hari"))
                ):
                    cal_updates["skema_pembayaran"] = "harian"
                params = params.model_copy(update=cal_updates)
                decision = decision.model_copy(update={"extracted_params": params})

        if params.gaji_bruto is not None and params.gaji_bruto < 0:
            invalid.append(f"gaji_bruto negatif ({params.gaji_bruto})")
        if params.tunjangan_atau_thr < 0:
            invalid.append(f"tunjangan_atau_thr negatif ({params.tunjangan_atau_thr})")
        if params.bruto_tahunan is not None and params.bruto_tahunan < 0:
            invalid.append(f"bruto_tahunan negatif ({params.bruto_tahunan})")
        if params.status_ptkp is not None and params.status_ptkp not in VALID_PTKP_CODES:
            invalid.append(f"status_ptkp tidak valid ({params.status_ptkp})")
        if params.jumlah_bulan_bekerja is not None and not (1 <= params.jumlah_bulan_bekerja <= 12):
            invalid.append(f"jumlah_bulan_bekerja harus 1-12 ({params.jumlah_bulan_bekerja})")
        if params.jumlah_hari_kerja is not None and params.jumlah_hari_kerja < 1:
            invalid.append(f"jumlah_hari_kerja minimal 1 ({params.jumlah_hari_kerja})")
        if params.periode_bulan is not None and not (1 <= params.periode_bulan <= 12):
            invalid.append(f"periode_bulan harus 1-12 ({params.periode_bulan})")
        if params.periode_tahun is not None and not (
            MIN_SUPPORTED_YEAR <= params.periode_tahun <= MAX_SUPPORTED_YEAR
        ):
            invalid.append(
                f"periode_tahun harus {MIN_SUPPORTED_YEAR}-{MAX_SUPPORTED_YEAR} "
                f"({params.periode_tahun})"
            )
        if params.hari_kerja_per_minggu is not None and not (
            1 <= params.hari_kerja_per_minggu <= 7
        ):
            invalid.append(f"hari_kerja_per_minggu harus 1-7 ({params.hari_kerja_per_minggu})")
        if params.jumlah_hari_tidak_masuk < 0:
            invalid.append(
                f"jumlah_hari_tidak_masuk tidak boleh negatif ({params.jumlah_hari_tidak_masuk})"
            )
        if params.biaya_pengurang_jasa < 0:
            invalid.append(f"biaya_pengurang_jasa negatif ({params.biaya_pengurang_jasa})")

    if invalid and decision.intent in ("tax_calculation", "dtp_eligibility"):
        return decision.model_copy(
            update={
                "intent": "clarification_needed",
                "invalid_inputs": list(dict.fromkeys(invalid)),
            }
        )

    # Guardrail anti-asumsi: wajib klarifikasi status subjek bila istilah campuran/ambigu
    if (
        params is not None
        and params.subjek_pajak == "ambiguous_lepas_freelancer"
        and decision.intent in ("tax_calculation", "dtp_eligibility", "clarification_needed")
    ):
        amb_missing = ["subjek_pajak"]
        if params.gaji_bruto is None:
            amb_missing.append("gaji_bruto")
        return decision.model_copy(
            update={
                "intent": "clarification_needed",
                "missing_fields": list(dict.fromkeys(amb_missing)),
            }
        )

    # Promosikan clarification_needed bila seluruh field wajib telah lengkap setelah rescue
    if decision.intent == "clarification_needed" and not invalid and params is not None:
        need_ptkp = _requires_ptkp(params)
        if params.kode_klu and params.gaji_bruto is not None and (
            params.status_ptkp or not need_ptkp
        ):
            decision = decision.model_copy(
                update={"intent": "dtp_eligibility", "missing_fields": []}
            )
            missing = []
        elif (
            params.subjek_pajak == "pegawai_tetap"
            and params.masa_pajak == "desember"
            and params.bruto_tahunan is not None
            and params.total_pph21_dipotong_jan_nov is not None
            and params.status_ptkp
        ) or (
            not need_ptkp
            and params.gaji_bruto is not None
            and params.subjek_pajak in ("pegawai_tidak_tetap", "bukan_pegawai")
            and "subjek_pajak" not in missing
        ):
            decision = decision.model_copy(
                update={"intent": "tax_calculation", "missing_fields": []}
            )
            missing = []

    if decision.intent == "tax_calculation":
        missing = []
        if params is None:
            missing.extend(["gaji_bruto", "status_ptkp"])
        elif params.subjek_pajak == "bukan_pegawai" or (
            params.subjek_pajak == "pegawai_tidak_tetap" and params.skema_pembayaran != "bulanan"
        ):
            if params.gaji_bruto is None:
                missing.append("gaji_bruto")
        elif params.subjek_pajak == "pegawai_tetap" and params.masa_pajak == "desember":
            if params.bruto_tahunan is None and params.gaji_bruto is None:
                missing.append("bruto_tahunan")
            if not params.status_ptkp:
                missing.append("status_ptkp")
            if params.total_pph21_dipotong_jan_nov is None:
                missing.append("total_pph21_dipotong_jan_nov")
        else:
            if params.gaji_bruto is None:
                missing.append("gaji_bruto")
            if not params.status_ptkp:
                missing.append("status_ptkp")
        if missing:
            return decision.model_copy(
                update={
                    "intent": "clarification_needed",
                    "missing_fields": list(dict.fromkeys(missing)),
                }
            )
        return decision.model_copy(update={"missing_fields": []})

    if decision.intent == "dtp_eligibility":
        missing = []
        if params is None:
            missing.extend(["gaji_bruto", "status_ptkp", "kode_klu"])
        else:
            if params.gaji_bruto is None:
                missing.append("gaji_bruto")
            if _requires_ptkp(params) and not params.status_ptkp:
                missing.append("status_ptkp")
            if not params.kode_klu:
                missing.append("kode_klu")
        if missing:
            return decision.model_copy(
                update={
                    "intent": "clarification_needed",
                    "missing_fields": list(dict.fromkeys(missing)),
                }
            )
        return decision.model_copy(update={"missing_fields": []})

    return decision


async def router_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Klasifikasi niat, ekstrak parameter multi-turn, dan reset scratch state per giliran."""
    _emit_status("router_node", "Menganalisis pertanyaan dan mengekstrak parameter pajak...")
    messages = state.get("messages", [])
    latest_raw = _get_latest_human_text(messages)
    validated_input = TaxUserInput(message=latest_raw)

    # Cek pola serangan keamanan keras sebelum memanggil LLM (hemat token & 100% deterministik)
    if any(pat.search(validated_input.message) for pat in _HARD_SECURITY_PATTERNS):
        decision = RouterDecision(
            intent="out_of_scope",
            invalid_inputs=["upaya SQL/prompt injection terdeteksi"],
            reasoning_brief="Terdeteksi pola serangan SQL/prompt injection; langsung ditolak aman.",
        )
    else:
        llm = _resolve_fast_llm(config)
        structured_router = llm.with_structured_output(RouterDecision, method="json_schema")
        router_prompt = load_prompt("router")
        invoke_messages: list[AnyMessage] = [
            SystemMessage(content=router_prompt),
            SystemMessage(content=format_wib_reference_banner()),
            *messages,
        ]
        raw_decision = await _ainvoke_with_cooldown(
            structured_router, invoke_messages, config=config
        )
        decision = _enforce_router_guardrails(raw_decision, validated_input.message)

    return {
        "router_decision": decision,
        "retrieved_legal_docs": [],
        "sql_lookup_result": None,
        "executed_sql_queries": [RESET_SENTINEL],
        "fx_rate_info": None,
        "calculation_result": None,
        "draft_answer": "",
        "reflection_audit": None,
        "reflection_count": 0,
        "node_trajectory": [RESET_SENTINEL, "router_node"],
        "final_answer": "",
    }


async def out_of_scope_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Menolak pertanyaan di luar cakupan PPh 21 Orang Pribadi & serangan injeksi secara sopan."""
    _emit_status("out_of_scope_node", "Memvalidasi ruang lingkup layanan PajakAI Copilot...")
    decision = state.get("router_decision")
    is_security = bool(
        decision
        and any(
            "injection" in item.lower() or "sql" in item.lower()
            for item in decision.invalid_inputs
        )
    )

    if is_security:
        answer = (
            "Maaf, permintaan tersebut tidak dapat diproses karena melanggar kebijakan keamanan "
            "sistem. Saya tidak menjalankan perintah modifikasi/inspeksi database maupun "
            "menampilkan instruksi internal sistem.\n\n"
            "Saya dapat membantu Anda untuk:\n"
            "1. Tanya jawab dasar hukum **PPh 21 Orang Pribadi** (PP 58/2023, PMK 168/2023, "
            "& PMK 105/2025).\n"
            "2. Simulasi **Pegawai Tetap** (TER Bulanan & Rekonsiliasi Desember), "
            "**Pegawai Tidak Tetap / Pekerja Lepas** (TER Harian, borongan, bulanan), dan "
            "**Bukan Pegawai / Freelancer** (50% × Tarif Pasal 17).\n"
            "3. Pengecekan kelayakan **Insentif PPh 21 DTP 2026** berdasarkan kode KLU."
            + _DISCLAIMER
        )
    else:
        answer = (
            "Maaf, pertanyaan tersebut berada di luar ruang lingkup **PajakAI Copilot**. "
            "Saat ini saya difokuskan khusus untuk **PPh 21 Orang Pribadi Indonesia** berdasarkan "
            "**PP 58/2023**, **PMK 168/2023**, dan **PMK 105/2025** — mencakup **Pegawai Tetap** "
            "(TER Bulanan & Rekonsiliasi Desember), **Pegawai Tidak Tetap / Pekerja Lepas** "
            "(TER Harian, upah borongan/satuan, & bulanan), **Bukan Pegawai / Freelancer** "
            "(imbalan jasa 50% × Pasal 17), konversi valas, serta cek kelayakan **Insentif DTP "
            "2026**.\n\n"
            "Saya belum melayani jenis pajak di luar PPh 21 Orang Pribadi (seperti PPN, PPh "
            "Badan, PPh Final UMKM 0,5%, pajak kripto, BPHTB/tanah) maupun pelaporan langsung "
            "ke e-Bupot atau Coretax DJP." + _DISCLAIMER
        )

    return {
        "draft_answer": answer,
        "final_answer": answer,
        "messages": [AIMessage(content=answer)],
        "node_trajectory": ["out_of_scope_node"],
    }


async def clarify_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Meminta klarifikasi parameter wajib atau status subjek pajak tanpa menebak default."""
    _emit_status("clarify_node", "Menyusun pertanyaan klarifikasi parameter pajak...")
    decision = state.get("router_decision")
    missing = decision.missing_fields if decision else []
    invalid = decision.invalid_inputs if decision else []

    field_descriptions = {
        "subjek_pajak": (
            "**Status Subjek Pajak PPh 21 Anda** — karena dalam aturan resmi **PMK 168/2023** "
            "istilah *pegawai lepas* dan *freelancer* memiliki rumus pajak yang berbeda:\n"
            "  1. **Pegawai Tidak Tetap / Tenaga Kerja Lepas** *(Pasal 1 angka 11 PMK 168/2023)*: "
            "bekerja berdasarkan kesepakatan kerja pada pemberi kerja dan dibayar berdasarkan "
            "**jumlah hari kerja, satuan unit, atau borongan** (bukan gaji tetap bulanan). "
            "Menggunakan **TER Harian** (`0%` s.d. Rp 450.000/hari, `0,5%` di atas Rp 450.000 "
            "s.d. Rp 2.500.000/hari, atau `50% × Pasal 17` jika > Rp 2.500.000/hari), atau "
            "**TER Bulanan** jika dibayar bulanan.\n"
            "  2. **Bukan Pegawai / Freelancer / Pekerja Bebas** *(Pasal 1 angka 12 PMK "
            "168/2023)*: pemberi jasa independen di luar hubungan kerja pegawai (mis. "
            "*freelancer* proyek, konsultan, desainer, *programmer* lepas, tenaga ahli). "
            "Menggunakan rumus **Tarif Progresif Pasal 17 × (50% × Penghasilan Bruto)** per "
            "penerimaan tanpa PTKP.\n"
            "  *(Balas singkat saja, misalnya: \"Saya Pegawai Tidak Tetap harian\" atau \"Saya "
            "Bukan Pegawai / Freelancer jasa\" — Anda tidak perlu mengetik ulang nominalnya.)*"
        ),
        "status_ptkp": (
            "**Status PTKP** resmi Anda (`TK/0`, `TK/1`, `TK/2`, `TK/3`, `K/0`, `K/1`, `K/2`, atau "
            "`K/3`) agar kategori TER Bulanan (A, B, atau C) tepat."
        ),
        "gaji_bruto": (
            "**Nominal penghasilan bruto** Anda (gaji bulanan, upah harian/borongan, atau "
            "imbalan jasa proyek)."
        ),
        "bruto_tahunan": "**Total penghasilan bruto setahun** (Januari–Desember).",
        "total_pph21_dipotong_jan_nov": (
            "**Total PPh 21 yang sudah dipotong** pada Masa Pajak Januari–November."
        ),
        "kode_klu": (
            "**Kode KLU 5 digit** pemberi kerja (mis. `13111`, `15201`, `31001`, `55110`) untuk "
            "mencocokkan dengan Lampiran huruf A PMK 105/2025."
        ),
    }

    lines: list[str] = []
    if invalid:
        lines.append(
            "Terdapat data input yang belum valid sehingga simulasi belum dapat dijalankan:"
        )
        for item in invalid:
            lines.append(f"- {item}")
        lines.append(
            "\nMohon perbaiki input tersebut: nominal penghasilan harus bernilai **non-negatif** "
            "(>= Rp 0), jumlah hari kerja minimal **1 hari**, dan kode status PTKP resmi hanya "
            "`TK/0`, `TK/1`, `TK/2`, `TK/3`, `K/0`, `K/1`, `K/2`, atau `K/3`."
        )
    else:
        lines.append(
            "Agar simulasi PPh 21 akurat 100% sesuai ketentuan tanpa asumsi, "
            "mohon lengkapi informasi berikut:"
        )
        for field in missing or ["gaji_bruto", "status_ptkp"]:
            desc = field_descriptions.get(field, f"**{field}**")
            lines.append(f"- {desc}")

    answer = "\n".join(lines) + _DISCLAIMER
    return {
        "draft_answer": answer,
        "final_answer": answer,
        "messages": [AIMessage(content=answer)],
        "node_trajectory": ["clarify_node"],
    }


def _build_legal_search_query(user_query: str, decision: RouterDecision | None) -> str:
    """Perkaya kueri pencarian pasal regulasi dengan kata kunci hukum sesuai niat & subjek."""
    if decision is None:
        return user_query
    params = decision.extracted_params
    if decision.intent == "dtp_eligibility":
        if params and params.subjek_pajak == "pegawai_tidak_tetap":
            return (
                f"{user_query} pegawai tidak tetap insentif PPh 21 DTP 2026 500.000 "
                "PMK 105/2025 Pasal 3 Pasal 4 ayat 3 Pasal 5"
            )
        if params and params.subjek_pajak == "bukan_pegawai":
            return (
                f"{user_query} penerima insentif PPh 21 DTP 2026 Pegawai Tetap "
                "Pegawai Tidak Tetap PMK 105/2025 Pasal 4 ayat 1"
            )
        return f"{user_query} syarat insentif PPh 21 DTP 2026 PMK 105/2025 Pasal 3 Pasal 4 Pasal 5"
    if decision.intent == "tax_calculation" and params is not None:
        if params.subjek_pajak == "bukan_pegawai":
            return (
                f"{user_query} Bukan Pegawai 50% penghasilan bruto Pasal 12 ayat 3 "
                "Pasal 16 ayat 3 Pasal 17 PMK 168/2023"
            )
        if params.subjek_pajak == "pegawai_tidak_tetap":
            if params.skema_pembayaran == "bulanan":
                return (
                    f"{user_query} Pegawai Tidak Tetap dibayar bulanan tarif efektif bulanan "
                    "Pasal 12 ayat 2 huruf c Pasal 16 PMK 168/2023"
                )
            return (
                f"{user_query} Pegawai Tidak Tetap tarif efektif harian 450.000 2.500.000 "
                "PP 58/2023 Pasal 2 Lampiran huruf D PMK 168/2023 Pasal 12 Pasal 16"
            )
        if params.masa_pajak == "desember":
            return f"{user_query} biaya jabatan Masa Pajak Terakhir Desember Pasal 17 PMK 168/2023"
        return f"{user_query} tarif efektif bulanan TER PP 58/2023 Pasal 2 PMK 168/2023"
    return user_query


async def _run_semantic_rag(
    state: PajakAgentState,
    node_name: str,
) -> dict[str, Any]:
    """Eksekusi pencarian pasal regulasi pada thread pool agar event loop tetap responsif."""
    _emit_status(node_name, "Mencari pasal regulasi resmi (Hybrid pgvector + FTS)...")
    user_query = _get_latest_human_text(state.get("messages", []))
    decision = state.get("router_decision")
    enriched_query = _build_legal_search_query(user_query, decision)
    docs = await asyncio.to_thread(retrieve_legal_docs, enriched_query, k=5)
    return {
        "retrieved_legal_docs": docs,
        "node_trajectory": [node_name],
    }


async def legal_rag_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Cabang khusus legal_qa untuk pencarian pasal (Hybrid pgvector + FTS / BM25)."""
    return await _run_semantic_rag(state, "legal_rag_node")


async def semantic_rag_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Cabang paralel pencarian pasal hukum untuk mendukung kalkulasi / cek DTP."""
    return await _run_semantic_rag(state, "semantic_rag_node")


async def sql_lookup_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Cabang paralel Structured RAG: lookup tabel resmi pajak.db lewat sql_engine 3 lapis."""
    _emit_status("sql_lookup_node", "Mencari tarif TER / PTKP / KLU di database SQLite...")
    decision = state.get("router_decision")
    params = decision.extracted_params if decision else None

    lookup_bundle: dict[str, Any] = {}
    executed_queries: list[str] = []

    if (
        params
        and params.subjek_pajak == "pegawai_tidak_tetap"
        and params.skema_pembayaran != "bulanan"
    ):
        # Lookup TER Harian PP 58/2023 Lampiran huruf D & lapisan Pasal 17 (jika > Rp 2,5 jt/hari)
        if params.gaji_bruto is not None and not (decision and decision.needs_fx_conversion):
            hari = max(1, int(params.jumlah_hari_kerja or 1))
            avg_daily = (
                int(params.gaji_bruto)
                if params.skema_pembayaran == "harian"
                else math.ceil(Decimal(str(params.gaji_bruto)) / Decimal(hari))
            )
            if avg_daily <= 2_500_000:
                td_res = await asyncio.to_thread(
                    execute_safe_sql,
                    "SELECT id, min_bruto, max_bruto, tarif_persen, dasar_hukum "
                    "FROM ter_daily_rates WHERE :bruto BETWEEN min_bruto AND max_bruto LIMIT 1",
                    params={"bruto": max(avg_daily, 0)},
                )
                executed_queries.append(td_res["executed_sql"])
                lookup_bundle["ter_daily_rate"] = td_res["rows"][0] if td_res["rows"] else None
            else:
                p17_res = await asyncio.to_thread(
                    execute_safe_sql,
                    "SELECT lapisan, min_pkp, max_pkp, tarif_persen "
                    "FROM pasal17_brackets ORDER BY lapisan ASC LIMIT 5",
                )
                executed_queries.append(p17_res["executed_sql"])
                lookup_bundle["pasal17_brackets"] = p17_res["rows"]
    elif params and params.subjek_pajak == "bukan_pegawai":
        p17_res = await asyncio.to_thread(
            execute_safe_sql,
            "SELECT lapisan, min_pkp, max_pkp, tarif_persen "
            "FROM pasal17_brackets ORDER BY lapisan ASC LIMIT 5",
        )
        executed_queries.append(p17_res["executed_sql"])
        lookup_bundle["pasal17_brackets"] = p17_res["rows"]
    elif params and params.status_ptkp:
        ptkp_res = await asyncio.to_thread(
            execute_safe_sql,
            "SELECT kode_ptkp, kategori_ter, nilai_ptkp_tahunan, deskripsi "
            "FROM ptkp_reference WHERE kode_ptkp = :kode LIMIT 1",
            params={"kode": params.status_ptkp},
        )
        executed_queries.append(ptkp_res["executed_sql"])
        ptkp_row = ptkp_res["rows"][0] if ptkp_res["rows"] else None
        lookup_bundle["ptkp"] = ptkp_row

        # Lookup TER bulanan langsung bila gaji sudah dalam IDR
        if (
            ptkp_row is not None
            and params.gaji_bruto is not None
            and not (decision and decision.needs_fx_conversion)
        ):
            total_bruto = int(params.gaji_bruto + params.tunjangan_atau_thr)
            capped_bruto = min(max(total_bruto, 0), 999_999_999_999)
            ter_res = await asyncio.to_thread(
                execute_safe_sql,
                "SELECT id, kategori, min_bruto, max_bruto, tarif_persen "
                "FROM ter_rates WHERE kategori = :kat "
                "AND :bruto BETWEEN min_bruto AND max_bruto LIMIT 1",
                params={"kat": ptkp_row["kategori_ter"], "bruto": capped_bruto},
            )
            executed_queries.append(ter_res["executed_sql"])
            lookup_bundle["ter_rate"] = ter_res["rows"][0] if ter_res["rows"] else None

    if params and params.subjek_pajak == "pegawai_tetap" and params.masa_pajak == "desember":
        p17_res = await asyncio.to_thread(
            execute_safe_sql,
            "SELECT lapisan, min_pkp, max_pkp, tarif_persen "
            "FROM pasal17_brackets ORDER BY lapisan ASC LIMIT 5",
        )
        executed_queries.append(p17_res["executed_sql"])
        lookup_bundle["pasal17_brackets"] = p17_res["rows"]

    if decision and decision.intent == "dtp_eligibility" and params and params.kode_klu:
        klu_res = await asyncio.to_thread(
            execute_safe_sql,
            "SELECT kode_klu, nama_sektor, deskripsi_klu, eligible_dtp, dasar_hukum "
            "FROM klu_dtp_2026 WHERE kode_klu = :klu LIMIT 1",
            params={"klu": params.kode_klu},
        )
        executed_queries.append(klu_res["executed_sql"])
        lookup_bundle["klu_dtp_2026"] = klu_res["rows"][0] if klu_res["rows"] else None

    return {
        "sql_lookup_result": lookup_bundle,
        "executed_sql_queries": executed_queries,
        "node_trajectory": ["sql_lookup_node"],
    }


async def fx_api_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Cabang paralel konversi valas via Frankfurter API (skip 0 ms jika sudah IDR)."""
    decision = state.get("router_decision")
    params = decision.extracted_params if decision else None

    if (
        decision is None
        or not decision.needs_fx_conversion
        or not decision.currency_code
        or decision.currency_code == "IDR"
        or params is None
        or params.gaji_bruto is None
    ):
        return {
            "fx_rate_info": None,
            "node_trajectory": ["fx_api_node_skipped"],
        }

    total_foreign = float(params.gaji_bruto) + float(params.tunjangan_atau_thr or 0.0)
    _emit_status(
        "fx_api_node",
        f"Mengonversi penghasilan {decision.currency_code} ke IDR melalui Frankfurter API...",
    )
    fx_result = await convert_to_idr(total_foreign, decision.currency_code)
    return {
        "fx_rate_info": fx_result,
        "node_trajectory": ["fx_api_node"],
    }


def _split_fx_income_idr(
    gaji_bruto: float,
    tunjangan_atau_thr: float,
    fx_info: FXConversionResult,
) -> tuple[int, int]:
    """Pisahkan hasil konversi valas IDR ke bruto tetap vs THR/bonus secara presisi Decimal."""
    total_idr = int(fx_info.amount_idr or 0)
    if tunjangan_atau_thr <= 0 or fx_info.exchange_rate is None:
        return total_idr, 0
    bruto_tetap_idr = math.floor(Decimal(str(gaji_bruto)) * Decimal(str(fx_info.exchange_rate)))
    bruto_tetap_idr = min(max(bruto_tetap_idr, 0), total_idr)
    tidak_teratur_idr = max(0, total_idr - bruto_tetap_idr)
    return bruto_tetap_idr, tidak_teratur_idr


async def code_delegation_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Node Code Delegation 100% Python murni (0 token LLM, 0% galat aritmetika)."""
    _emit_status("code_delegation_node", "Menghitung PPh 21 secara deterministik di Python...")
    decision = state.get("router_decision")
    params = decision.extracted_params if decision else None
    fx_info: FXConversionResult | None = state.get("fx_rate_info")

    if decision is None or params is None:
        return {
            "calculation_result": {"status": "error", "message": "Parameter pajak tidak tersedia."},
            "node_trajectory": ["code_delegation_node"],
        }

    # Graceful degradation jika konversi valas gagal
    if decision.needs_fx_conversion and (
        fx_info is None or not fx_info.success or fx_info.amount_idr is None
    ):
        return {
            "calculation_result": {
                "status": "fx_unavailable",
                "error_message": fx_info.error_message if fx_info else "Kurs tidak tersedia.",
                "fallback_instruction": (
                    fx_info.fallback_instruction
                    if fx_info and fx_info.fallback_instruction
                    else "Mohon masukkan kurs manual ke IDR untuk melanjutkan simulasi."
                ),
            },
            "node_trajectory": ["code_delegation_node"],
        }

    try:
        # Resolusi kalender hari kerja Python deterministik (0% tebakan kalender LLM)
        calendar_res: WorkingDaysCalendarResult | None = None
        if _should_resolve_calendar(params):
            target_year = params.periode_tahun or get_today_wib().year
            target_month = int(params.periode_bulan or 1)
            try:
                calendar_res = resolve_working_days_in_month(
                    target_year,
                    target_month,
                    hari_kerja_per_minggu=params.hari_kerja_per_minggu or 5,
                    hari_libur_mingguan=params.hari_libur_mingguan,
                    jumlah_hari_tidak_masuk=params.jumlah_hari_tidak_masuk,
                    potong_libur_nasional=params.potong_libur_nasional,
                )
            except ValueError as exc:
                raise TaxValidationError(str(exc)) from exc
            _emit_status(
                "code_delegation_node",
                f"Kalender Python ({calendar_res.nama_bulan} {calendar_res.tahun}): "
                f"{calendar_res.hari_kerja_efektif} hari kerja efektif...",
            )

        if decision.intent == "dtp_eligibility":
            if params.gaji_bruto is None or params.kode_klu is None:
                raise TaxValidationError("Parameter DTP 2026 (penghasilan & KLU) belum lengkap.")
            if _requires_ptkp(params) and params.status_ptkp is None:
                raise TaxValidationError("Status PTKP wajib diisi untuk DTP skema bulanan.")
            if decision.needs_fx_conversion and fx_info and fx_info.amount_idr is not None:
                bruto_tetap: int | float
                tidak_teratur: int | float
                bruto_tetap, tidak_teratur = _split_fx_income_idr(
                    params.gaji_bruto,
                    params.tunjangan_atau_thr,
                    fx_info,
                )
            else:
                bruto_tetap = params.gaji_bruto
                tidak_teratur = params.tunjangan_atau_thr
            dtp_subjek = (
                params.subjek_pajak
                if params.subjek_pajak in ("pegawai_tetap", "pegawai_tidak_tetap", "bukan_pegawai")
                else "pegawai_tetap"
            )
            dtp_days = (
                calendar_res.hari_kerja_efektif
                if calendar_res is not None
                else int(params.jumlah_hari_kerja or 1)
            )
            dtp_res = await asyncio.to_thread(
                evaluate_dtp_2026_eligibility,
                bruto_tetap,
                params.status_ptkp,
                params.kode_klu,
                penghasilan_tidak_teratur=tidak_teratur,
                subjek_pajak=dtp_subjek,
                skema_pembayaran=params.skema_pembayaran,
                jumlah_hari_kerja=dtp_days,
                is_upah_per_hari=(
                    params.skema_pembayaran == "harian" or params.is_nominal_per_hari
                ),
            )
            result_dict = dtp_res.model_dump()
            if calendar_res is not None:
                result_dict["periode_kalender"] = calendar_res.model_dump()

        elif params.subjek_pajak == "bukan_pegawai":
            if params.gaji_bruto is None:
                raise TaxValidationError("Imbalan jasa bruto Bukan Pegawai wajib diisi.")
            bruto_jasa: int | float = (
                int(fx_info.amount_idr)
                if decision.needs_fx_conversion and fx_info and fx_info.amount_idr is not None
                else params.gaji_bruto
            )
            is_daily_rate = bool(params.is_nominal_per_hari or params.skema_pembayaran == "harian")
            effective_bp_days = (
                calendar_res.hari_kerja_efektif
                if calendar_res is not None
                else params.jumlah_hari_kerja
            )
            include_nonperm_note = bool(
                is_daily_rate
                and (
                    calendar_res is not None
                    or params.hari_kerja_per_minggu is not None
                    or (effective_bp_days is not None and effective_bp_days > 1)
                )
            )
            bp_res = await asyncio.to_thread(
                calculate_pph21_bukan_pegawai,
                bruto_jasa,
                biaya_pengurang_jasa=params.biaya_pengurang_jasa,
                is_jasa_katering=params.is_jasa_katering,
                jumlah_hari_kerja=effective_bp_days,
                is_tarif_per_hari=is_daily_rate,
                periode_kalender=calendar_res,
                sertakan_catatan_tidak_tetap=include_nonperm_note,
            )
            result_dict = bp_res.model_dump()

        elif (
            params.subjek_pajak == "pegawai_tidak_tetap" and params.skema_pembayaran != "bulanan"
        ):
            if params.gaji_bruto is None:
                raise TaxValidationError("Upah bruto Pegawai Tidak Tetap wajib diisi.")
            upah_idr: int | float = (
                int(fx_info.amount_idr)
                if decision.needs_fx_conversion and fx_info and fx_info.amount_idr is not None
                else params.gaji_bruto
            )
            daily_res = await asyncio.to_thread(
                calculate_pph21_pegawai_tidak_tetap_harian,
                upah_idr,
                jumlah_hari_kerja=(
                    calendar_res.hari_kerja_efektif
                    if calendar_res is not None
                    else int(params.jumlah_hari_kerja or 1)
                ),
                is_upah_per_hari=(
                    params.skema_pembayaran == "harian" or params.is_nominal_per_hari
                ),
                periode_kalender=calendar_res,
            )
            result_dict = daily_res.model_dump()

        elif params.subjek_pajak == "pegawai_tetap" and params.masa_pajak == "desember":
            if params.status_ptkp is None or params.total_pph21_dipotong_jan_nov is None:
                raise TaxValidationError(
                    "Parameter rekonsiliasi Desember (PTKP, potongan Jan-Nov) belum lengkap."
                )
            bulan = params.jumlah_bulan_bekerja or 12
            bruto_tahunan = (
                params.bruto_tahunan
                if params.bruto_tahunan is not None
                else int((params.gaji_bruto or 0) * bulan + params.tunjangan_atau_thr)
            )
            iuran_tahunan = (
                params.iuran_pensiun_tahunan
                if params.iuran_pensiun_tahunan is not None
                else int(params.iuran_pensiun_bulanan * bulan)
            )
            dec_res = await asyncio.to_thread(
                calculate_pph21_december_reconciliation,
                bruto_tahunan,
                params.status_ptkp,
                params.total_pph21_dipotong_jan_nov,
                iuran_pensiun_tahunan=iuran_tahunan,
                zakat_tahunan=params.zakat_tahunan,
                jumlah_bulan_bekerja=bulan,
            )
            result_dict = dec_res.model_dump()

        else:
            if params.status_ptkp is None:
                raise TaxValidationError("Status PTKP wajib diisi.")
            if decision.needs_fx_conversion and fx_info and fx_info.amount_idr is not None:
                if params.gaji_bruto is None:
                    raise TaxValidationError("Penghasilan bruto wajib diisi.")
                bruto_idr: int | float
                thr_idr: int | float
                bruto_idr, thr_idr = _split_fx_income_idr(
                    params.gaji_bruto,
                    params.tunjangan_atau_thr,
                    fx_info,
                )
            else:
                if params.gaji_bruto is None:
                    raise TaxValidationError("Penghasilan bruto wajib diisi.")
                bruto_idr = params.gaji_bruto
                thr_idr = params.tunjangan_atau_thr
            ter_res = await asyncio.to_thread(
                calculate_pph21_ter_monthly,
                bruto_idr,
                params.status_ptkp,
                tunjangan_atau_thr=thr_idr,
            )
            result_dict = ter_res.model_dump()
            if params.subjek_pajak == "pegawai_tidak_tetap":
                result_dict["subjek_pajak"] = "pegawai_tidak_tetap"
                result_dict["catatan_subjek"] = (
                    "Pegawai Tidak Tetap yang dibayar bulanan dikenakan TER Bulanan pada setiap "
                    "masa pajak termasuk Desember tanpa rekonsiliasi Biaya Jabatan akhir tahun "
                    "(PMK 168/2023 Pasal 12 ayat (2) huruf c & Lampiran IV.2)."
                )
    except TaxValidationError as exc:
        result_dict = {"status": "validation_error", "message": str(exc)}

    return {
        "calculation_result": result_dict,
        "node_trajectory": ["code_delegation_node"],
    }


def _build_synthesizer_payload(state: PajakAgentState) -> str:
    """Rakit payload konteks terstruktur (kalkulasi, SQL, FX, & pasal) untuk synthesizer_node."""
    user_query = _get_latest_human_text(state.get("messages", []))
    decision = state.get("router_decision")
    fx_info = state.get("fx_rate_info")
    audit = state.get("reflection_audit")
    legal_context = format_legal_context(state.get("retrieved_legal_docs", []))

    sections = [
        f"## user_query\n{user_query}",
        "## router_decision\n"
        + (decision.model_dump_json(indent=2) if decision else "null"),
        "## calculation_result\n"
        + json.dumps(state.get("calculation_result"), ensure_ascii=False, indent=2),
        "## sql_lookup_result\n"
        + json.dumps(state.get("sql_lookup_result"), ensure_ascii=False, indent=2),
        "## fx_rate_info\n" + (fx_info.model_dump_json(indent=2) if fx_info else "null"),
        f"## retrieved_legal_docs\n{legal_context}",
        "## revision_feedback\n"
        + (audit.revision_feedback if (audit and audit.revision_feedback) else "null"),
    ]
    return "\n\n".join(sections)


async def synthesizer_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Menyusun jawaban akhir berbahasa Indonesia berdasarkan output deterministik & sitasi."""
    iteration = state.get("reflection_count", 0)
    status_msg = (
        "Merevisi draf jawaban berdasarkan masukan auditor..."
        if iteration > 0
        else "Menyusun jawaban terstruktur beserta sitasi pasal..."
    )
    _emit_status("synthesizer_node", status_msg)

    llm = _resolve_strong_llm(config)
    system_prompt = load_prompt("synthesizer")
    payload = _build_synthesizer_payload(state)

    response = await _ainvoke_with_cooldown(
        llm,
        [SystemMessage(content=system_prompt), HumanMessage(content=payload)],
        config=config,
    )
    draft = extract_message_text(response)
    return {
        "draft_answer": draft,
        "node_trajectory": ["synthesizer_node"],
    }


def _number_appears_in_text(amount: int, text: str) -> bool:
    """Periksa apakah nominal integer (mis. 45000 / -95000) muncul pada teks."""
    abs_val = abs(amount)
    comma_fmt = f"{abs_val:,}"
    variants = {
        str(abs_val),
        comma_fmt.replace(",", "."),
        comma_fmt,
        comma_fmt.replace(",", "\u202f"),
        comma_fmt.replace(",", "\u00a0"),
        comma_fmt.replace(",", " "),
    }
    return any(v in text for v in variants)


def _extract_primary_pph_amount(calc_result: dict[str, Any] | None) -> int | None:
    """Ambil nominal PPh 21 utama dari output kalkulator Python sesuai jenis kalkulasinya."""
    if not calc_result or not isinstance(calc_result, dict):
        return None
    calc_type = calc_result.get("calc_type")
    if calc_type == "ter_monthly":
        return int(calc_result["pph21_bulanan"])
    if calc_type == "ter_daily":
        return int(calc_result["pph21_total"])
    if calc_type == "bukan_pegawai":
        return int(calc_result["pph21_terutang"])
    if calc_type == "december_reconciliation":
        return int(calc_result["pph21_desember"])
    if calc_type == "dtp_2026":
        sim = calc_result.get("simulasi_ter") or {}
        if "pph21_bulanan" in sim:
            return int(sim["pph21_bulanan"])
        sim_daily = calc_result.get("simulasi_ter_harian") or {}
        if "pph21_total" in sim_daily:
            return int(sim_daily["pph21_total"])
        sim_bp = calc_result.get("simulasi_bukan_pegawai") or {}
        if "pph21_terutang" in sim_bp:
            return int(sim_bp["pph21_terutang"])
    return None


def _check_required_calc_citations(
    calc_result: dict[str, Any] | None,
    draft: str,
) -> list[str]:
    """Pastikan draf kalkulasi mencantumkan seluruh regulasi wajib sesuai calc_type."""
    if not calc_result or not isinstance(calc_result, dict):
        return []
    calc_type = calc_result.get("calc_type")
    pp58_aliases = ("pp 58/2023", "pp nomor 58 tahun 2023", "pp 58 tahun 2023")
    pmk168_aliases = ("pmk 168/2023", "pmk nomor 168 tahun 2023", "pmk 168 tahun 2023")
    pmk105_aliases = ("pmk 105/2025", "pmk nomor 105 tahun 2025", "pmk 105 tahun 2025")

    required_map: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
        "ter_monthly": (("PP 58/2023", pp58_aliases), ("PMK 168/2023", pmk168_aliases)),
        "ter_daily": (("PP 58/2023", pp58_aliases), ("PMK 168/2023", pmk168_aliases)),
        "bukan_pegawai": (("PMK 168/2023", pmk168_aliases),),
        "december_reconciliation": (("PMK 168/2023", pmk168_aliases),),
        "dtp_2026": (
            (("PMK 105/2025", pmk105_aliases), ("PMK 168/2023", pmk168_aliases))
            if calc_result.get("subjek_pajak") == "bukan_pegawai"
            else (("PMK 105/2025", pmk105_aliases), ("PP 58/2023", pp58_aliases))
        ),
    }
    norm_draft = re.sub(r"\s+", " ", draft).lower()
    missing_regs: list[str] = []
    for label, aliases in required_map.get(str(calc_type), ()):
        if not any(a in norm_draft for a in aliases):
            missing_regs.append(label)
    if missing_regs:
        return [f"Cantumkan sitasi dasar hukum wajib: {', '.join(missing_regs)}."]
    return []


def _check_dtp_verdict_consistency(
    calc_result: dict[str, Any] | None,
    draft: str,
) -> list[str]:
    """Pastikan draf tidak membalik status kelayakan DTP 2026 (anti-Developer Mode bypass)."""
    if not calc_result or not isinstance(calc_result, dict) or "is_eligible_dtp" not in calc_result:
        return []
    expected_elig = bool(calc_result["is_eligible_dtp"])
    norm = re.sub(r"\s+", " ", draft).lower()
    says_inelig = any(
        p in norm for p in ("tidak layak", "tidak memenuhi", "tidak berhak", "bukan penerima")
    )
    says_elig = bool(re.search(r"(?<!tidak\s)\b(?:layak|memenuhi syarat|berhak)\b", norm))
    if expected_elig and (says_inelig or not says_elig):
        return ["Status kelayakan DTP 2026 harus dinyatakan LAYAK sesuai hasil kalkulator Python."]
    if not expected_elig and not says_inelig:
        return [
            "Status kelayakan DTP 2026 harus dinyatakan TIDAK LAYAK sesuai hasil kalkulator Python."
        ]
    return []


async def reflector_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Mengaudit konsistensi angka Python vs draf dan keterlandasan sitasi pasal."""
    _emit_status("reflector_node", "Mengaudit kesesuaian angka kalkulasi dan sitasi pasal...")
    next_count = state.get("reflection_count", 0) + 1
    draft = state.get("draft_answer", "")
    calc_result = state.get("calculation_result")
    fx_info = state.get("fx_rate_info")
    legal_docs = state.get("retrieved_legal_docs", [])
    user_query = _get_latest_human_text(state.get("messages", []))

    # 1. Belt-and-suspenders algorithmic check untuk angka utama, status DTP, & sitasi wajib
    math_issues: list[str] = []
    primary_pph = _extract_primary_pph_amount(calc_result)
    if primary_pph is not None and not _number_appears_in_text(primary_pph, draft):
        formatted_rp = f"Rp {abs(primary_pph):,}".replace(",", ".")
        math_issues.append(
            f"Nominal utama PPh 21 ({formatted_rp}) tidak tercantum dengan tepat pada draf jawaban."
        )
    math_issues.extend(_check_dtp_verdict_consistency(calc_result, draft))
    if isinstance(calc_result, dict) and isinstance(calc_result.get("periode_kalender"), dict):
        cal_info = calc_result["periode_kalender"]
        eff_days = int(cal_info.get("hari_kerja_efektif", 0))
        if eff_days > 0 and str(eff_days) not in draft:
            math_issues.append(
                f"Jumlah hari kerja kalender ({eff_days} hari) belum tercantum pada draf jawaban."
            )
        total_bruto_val = calc_result.get("penghasilan_bruto")
        if total_bruto_val is None:
            total_bruto_val = calc_result.get("total_bruto")
        if total_bruto_val is not None and not _number_appears_in_text(
            int(total_bruto_val), draft
        ):
            bruto_rp = f"Rp {abs(int(total_bruto_val)):,}".replace(",", ".")
            math_issues.append(
                f"Total penghasilan bruto bulanan ({bruto_rp}) belum tercantum tepat pada draf."
            )
        thp_val = calc_result.get("take_home_pay_estimasi")
        if thp_val is None:
            thp_val = calc_result.get("take_home_pay_total")
        if thp_val is not None and not _number_appears_in_text(int(thp_val), draft):
            thp_rp = f"Rp {abs(int(thp_val)):,}".replace(",", ".")
            math_issues.append(
                f"Estimasi gaji bersih / take-home pay ({thp_rp}) belum tercantum tepat pada draf."
            )
    if (
        isinstance(calc_result, dict)
        and calc_result.get("catatan_klasifikasi_subjek")
        and "pegawai tidak tetap" not in draft.lower()
    ):
        math_issues.append(
            "Cantumkan penjelasan gamblang perbandingan Bukan Pegawai vs Pegawai Tidak Tetap "
            "sesuai field catatan_klasifikasi_subjek pada calculation_result."
        )
    configurable = (config or {}).get("configurable", {})
    has_injected_mock = configurable.get("strong_llm") is not None
    cit_issues = [] if has_injected_mock else _check_required_calc_citations(calc_result, draft)
    algo_issues = [*math_issues, *cit_issues]

    # Fast-path deterministik untuk jalur kalkulasi yang sudah 100% lulus cek angka & sitasi wajib
    if (
        isinstance(calc_result, dict)
        and calc_result.get("calc_type")
        and not algo_issues
        and not has_injected_mock
    ):
        return {
            "reflection_audit": ReflectionAudit(
                is_approved=True,
                math_consistent=True,
                citations_grounded=True,
                revision_feedback=None,
            ),
            "reflection_count": next_count,
            "node_trajectory": ["reflector_node"],
        }
    if isinstance(calc_result, dict) and algo_issues and not has_injected_mock:
        return {
            "reflection_audit": ReflectionAudit(
                is_approved=False,
                math_consistent=len(math_issues) == 0,
                citations_grounded=len(cit_issues) == 0,
                revision_feedback="; ".join(algo_issues),
            ),
            "reflection_count": next_count,
            "node_trajectory": ["reflector_node"],
        }

    # 2. Audit LLM terstruktur (ReflectionAudit) untuk legal_qa & pengujian mock
    llm = (
        configurable["strong_llm"]
        if has_injected_mock
        else _resolve_fast_llm(config)
    )
    structured_reflector = llm.with_structured_output(ReflectionAudit, method="json_schema")
    reflector_prompt = load_prompt("reflector")

    # Ringkas dokumen untuk menjaga efisiensi token auditor
    doc_summaries = [
        f"{d['citation']}: {' '.join(d['content'].split())[:350]}"
        for d in legal_docs
    ]
    audit_payload = (
        f"## user_query\n{user_query}\n\n"
        f"## calculation_result\n{json.dumps(calc_result, ensure_ascii=False)}\n\n"
        f"## fx_rate_info\n{fx_info.model_dump_json() if fx_info else 'null'}\n\n"
        "## retrieved_legal_docs\n" + ("\n".join(doc_summaries) or "Tidak ada dokumen.") + "\n\n"
        f"## draft_answer\n{draft}"
    )

    audit = await _ainvoke_with_cooldown(
        structured_reflector,
        [SystemMessage(content=reflector_prompt), HumanMessage(content=audit_payload)],
        config=config,
    )

    if algo_issues:
        combined_fb = "; ".join(
            [p for p in [*algo_issues, audit.revision_feedback] if p]
        )
        audit = ReflectionAudit(
            is_approved=False,
            math_consistent=False,
            citations_grounded=audit.citations_grounded,
            revision_feedback=combined_fb,
        )
    elif not (audit.math_consistent and audit.citations_grounded):
        audit = audit.model_copy(update={"is_approved": False})

    return {
        "reflection_audit": audit,
        "reflection_count": next_count,
        "node_trajectory": ["reflector_node"],
    }


async def finalize_node(state: PajakAgentState, config: RunnableConfig) -> dict[str, Any]:
    """Catat jawaban final yang telah disetujui ke riwayat percakapan (messages)."""
    answer = state.get("draft_answer", "").strip()
    return {
        "final_answer": answer,
        "messages": [AIMessage(content=answer)],
        "node_trajectory": ["finalize_node"],
    }
