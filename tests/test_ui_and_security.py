"""Unit & integration test lapisan antarmuka, keamanan demo publik, MCP Tools, dan FastAPI."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import gradio as gr
import httpx

from src.config import Settings, get_fast_llm
from src.graph.observability import anonymize_payload
from src.graph.workflow import (
    build_pajak_graph,
    delete_thread_checkpoint,
    open_checkpointer,
    run_agent_turn,
)
from src.rag.vector_store import retrieve_legal_docs
from src.schemas import VALID_PTKP_CODES, ExtractedTaxParams, ReflectionAudit, RouterDecision
from src.ui.api_server import create_app
from src.ui.chat_history import (
    MAX_SAVED_SESSIONS,
    build_history_radio_choices,
    deserialize_chat_messages,
    filter_sessions,
    normalize_sessions,
    upsert_session,
)
from src.ui.gradio_app import (
    _build_dec_handoff_prompt,
    _build_dtp_handoff_prompt,
    _build_flex_handoff_prompt,
    _build_ter_handoff_prompt,
    _clear_all_history_sessions,
    _clear_byok_session,
    _delete_active_session,
    _extract_starter_prompt,
    _format_dec_readout,
    _format_dtp_readout,
    _format_ter_readout,
    _pick_klu_from_table,
    _purge_session_threads,
    _run_quick_december,
    _run_quick_dtp,
    _run_quick_flex_panel,
    _run_quick_ter,
    _save_byok_session,
    _select_history_session,
    create_gradio_blocks,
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
    CHATBOT_LATEX_DELIMITERS,
    PTKP_DROPDOWN_CHOICES,
    build_pajakai_theme,
    format_markdown_for_ui,
)
from tests.conftest import FakeChatModel


class TestSlidingWindowRateLimiterAndIPExtraction:
    """Pengujian sliding-window IP rate limiter & ekstraksi IP aman di balik reverse proxy."""

    def test_blocks_16th_request_isolates_ips_and_resets_after_window(self) -> None:
        now_box = [1000.0]
        limiter = SlidingWindowRateLimiter(window_seconds=3600, clock=lambda: now_box[0])

        # 15 permintaan pertama dari IP A wajib diizinkan
        for idx in range(15):
            st = limiter.check_and_consume("203.0.113.10", limit=15)
            assert st.allowed is True
            assert st.remaining == 14 - idx

        # Permintaan ke-16 wajib ditolak dengan retry_after ~3600 detik
        blocked = limiter.check_and_consume("203.0.113.10", limit=15)
        assert blocked.allowed is False
        assert blocked.remaining == 0
        assert 3599 <= blocked.retry_after_seconds <= 3600

        # IP B yang berbeda tetap diizinkan
        other_ip = limiter.check_and_consume("203.0.113.99", limit=15)
        assert other_ip.allowed is True

        # Majukan jam 3601 detik -> IP A otomatis pulih dan memori lama dibersihkan
        now_box[0] += 3601.0
        recovered = limiter.check_and_consume("203.0.113.10", limit=15)
        assert recovered.allowed is True
        assert recovered.remaining == 14

    def test_extract_client_ip_proxy_awareness_and_anti_xff_spoofing(self) -> None:
        spoofed_req = SimpleNamespace(
            headers={"x-forwarded-for": "1.2.3.4, invalid-ip, 198.51.100.7"},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        # Secara default (trust_proxy=False) tidak boleh tertipu spoof header X-Forwarded-For
        assert extract_client_ip(spoofed_req, trust_proxy=False) == "127.0.0.1"
        # Di belakang Cloud Run (1 hop), ambil IP paling kanan (asli dari Google Edge),
        # bukan 1.2.3.4 yang dipalsukan penyerang di sisi kiri!
        assert extract_client_ip(spoofed_req, trust_proxy=True, trust_proxy_hops=1) == (
            "198.51.100.7"
        )
        # Dengan 2 proxy hop (mis. Cloudflare -> Cloud Run), ambil hop ke-2 dari kanan
        assert extract_client_ip(spoofed_req, trust_proxy=True, trust_proxy_hops=2) == "1.2.3.4"

    def test_global_budget_cap_and_bounded_memory_buckets(self) -> None:
        now_box = [1000.0]
        global_rl = GlobalBudgetRateLimiter(
            hourly_limit=2,
            daily_limit=3,
            clock=lambda: now_box[0],
        )
        assert global_rl.check_and_consume().allowed is True
        assert global_rl.check_and_consume().allowed is True
        # Permintaan ke-3 dalam 1 jam wajib diblokir secara global lintas IP
        blocked_hr = global_rl.check_and_consume()
        assert blocked_hr.allowed is False
        assert blocked_hr.client_ip == "global_hourly"

        # Majukan 1 jam + 1 detik -> kuota jam pulih, jatah ke-3 harian masuk, ke-4 diblokir harian
        now_box[0] += 3601.0
        assert global_rl.check_and_consume().allowed is True
        blocked_day = global_rl.check_and_consume()
        assert blocked_day.allowed is False
        assert blocked_day.client_ip == "global_daily"

        # Pastikan SlidingWindowRateLimiter membatasi jumlah bucket IP agar tahan banjir OOM
        bounded = SlidingWindowRateLimiter(window_seconds=3600, max_buckets=5)
        for i in range(40):
            bounded.check_and_consume(f"198.51.100.{i}", limit=15)
        assert len(bounded._hits) <= 5


class TestBYOKZeroLeakGuarantee:
    """Verifikasi isolasi BYOK: kunci API tidak pernah bocor ke UI, checkpoint, atau trace."""

    def test_byok_session_helpers_never_echo_secrets(self) -> None:
        fake_g = "AIzaSyDummySecretValueForUnitTest999"
        fake_q = "gsk_DummySecretGroqValueForUnitTest999"
        overrides, g_box, q_box, status_md = _save_byok_session(fake_g, fake_q)
        assert overrides == {"google_genai": fake_g, "groq": fake_q}
        # Textbox dikosongkan kembali dan status tidak pernah menampilkan nilai kunci
        assert g_box == ""
        assert q_box == ""
        assert fake_g not in status_md
        assert fake_q not in status_md

        cleared, _, _, clear_md = _clear_byok_session()
        assert cleared == {}
        assert "dihapus" in clear_md

        # Kunci terlalu pendek atau prefix palsu diabaikan agar tidak bisa naik kuota BYOK
        assert build_api_key_overrides("short", "   ") is None
        assert build_api_key_overrides("111111111111111111111111", "fake_groq_1234567890") is None

    def test_strict_byok_isolation_never_falls_back_to_server_keys(self) -> None:
        cfg = Settings(
            _env_file=None,
            GOOGLE_API_KEY="AIzaSyServerSecretGoogleKeyShouldNotLeak1",
            GROQ_API_KEY="gsk_ServerSecretGroqKeyShouldNotBeUsed123",
        )
        # Pengguna hanya membawa Google BYOK -> tidak boleh ada fallback ke Groq milik server!
        google_only = get_fast_llm(
            settings=cfg,
            api_key_overrides={"google_genai": "AIzaSyUserOwnedGoogleKeyOnly123456789"},
        )
        assert not hasattr(google_only, "fallbacks")

        # Pengguna hanya membawa Groq BYOK -> primary langsung pakai Groq milik pengguna!
        groq_only = get_fast_llm(
            settings=cfg,
            api_key_overrides={"groq": "gsk_UserOwnedGroqKeyOnly1234567890123"},
        )
        primary_runnable = getattr(groq_only, "runnable", groq_only)
        assert "gemini" not in str(getattr(primary_runnable, "model_name", "")).lower()

    async def test_delete_and_clear_history_also_purge_checkpointer_threads(self) -> None:
        decision = RouterDecision(
            intent="tax_calculation",
            extracted_params=ExtractedTaxParams(gaji_bruto=6_000_000, status_ptkp="TK/0"),
        )
        audit = ReflectionAudit(
            is_approved=True,
            math_consistent=True,
            citations_grounded=True,
            revision_feedback=None,
        )
        fake_llm = FakeChatModel(
            text_responses=["Estimasi PPh 21 Anda Rp 45.000 sesuai PP 58/2023 dan PMK 168/2023."],
            structured_map={RouterDecision: [decision], ReflectionAudit: [audit]},
        )
        mock_docs = [{"citation": "[PP 58/2023 | Pasal 2 | hlm. 4]", "content": "TER A"}]
        tid1 = "thread-delete-one-001"
        tid2 = "thread-delete-two-002"

        with patch("src.graph.nodes.retrieve_legal_docs", return_value=mock_docs):
            async with open_checkpointer(use_postgres=False, sqlite_path=":memory:") as cp:
                graph = build_pajak_graph(checkpointer=cp, enable_reflection=True)
                for tid in (tid1, tid2):
                    await run_agent_turn(
                        graph,
                        "Hitung PPh 21 gaji Rp 6.000.000 status TK/0",
                        thread_id=tid,
                        extra_configurable={"fast_llm": fake_llm, "strong_llm": fake_llm},
                    )
                    assert await cp.aget_tuple({"configurable": {"thread_id": tid}}) is not None

                # Hapus 1 sesi -> wajib terhapus di checkpointer, sesi lain tetap utuh
                assert await delete_thread_checkpoint(graph, tid1) is True
                assert await cp.aget_tuple({"configurable": {"thread_id": tid1}}) is None
                assert await cp.aget_tuple({"configurable": {"thread_id": tid2}}) is not None

                # Bersihkan sesi tersisa + abaikan thread_id ilegal
                assert await _purge_session_threads(graph, [tid2, "bad!\n"]) == 1
                assert await cp.aget_tuple({"configurable": {"thread_id": tid2}}) is None

    async def test_byok_keys_never_persisted_to_sqlite_checkpoint_or_trace(self) -> None:
        secret_google = "AIzaSyZeroLeakVerificationKey123456789"
        secret_groq = "gsk_ZeroLeakVerificationGroqKey123456789"

        decision = RouterDecision(
            intent="tax_calculation",
            extracted_params=ExtractedTaxParams(gaji_bruto=6_000_000, status_ptkp="TK/0"),
        )
        audit = ReflectionAudit(
            is_approved=True,
            math_consistent=True,
            citations_grounded=True,
            revision_feedback=None,
        )
        fake_llm = FakeChatModel(
            text_responses=[
                "Estimasi PPh 21 Anda Rp 45.000 sesuai PP 58/2023 dan PMK 168/2023.",
            ],
            structured_map={RouterDecision: [decision], ReflectionAudit: [audit]},
        )
        mock_docs = [{"citation": "[PP 58/2023 | Pasal 2 | hlm. 4]", "content": "TER A"}]

        with patch("src.graph.nodes.retrieve_legal_docs", return_value=mock_docs):
            async with open_checkpointer(use_postgres=False, sqlite_path=":memory:") as cp:
                graph = build_pajak_graph(checkpointer=cp, enable_reflection=True)
                state = await run_agent_turn(
                    graph,
                    "Hitung PPh 21 gaji Rp 6.000.000 status TK/0",
                    thread_id="thread-byok-audit",
                    api_key_overrides={"google_genai": secret_google, "groq": secret_groq},
                    extra_configurable={"fast_llm": fake_llm, "strong_llm": fake_llm},
                )
                saved_tuple = await cp.aget_tuple(
                    {"configurable": {"thread_id": "thread-byok-audit"}}
                )

        serialized_state = str(state)
        serialized_cp = str(saved_tuple)
        assert secret_google not in serialized_state
        assert secret_groq not in serialized_state
        assert secret_google not in serialized_cp
        assert secret_groq not in serialized_cp

        # Bahkan bila pengguna tak sengaja mengetik kunci di chat, anonymizer wajib menyamarkan
        redacted = anonymize_payload({" leaked ": f"{secret_google} {secret_groq}"})
        assert secret_google not in str(redacted)
        assert secret_groq not in str(redacted)


class TestMCPToolsAndQuickCalculators:
    """Pengujian 6 public MCP tools, Kalkulator Cepat, Slip Pajak, Riwayat Chat, & KaTeX."""

    def test_four_mcp_tools_accuracy_and_validation_errors(self) -> None:
        ter = hitung_pph21_ter(10_000_000, "TK/0")
        assert ter["status"] == "ok"
        assert ter["pph21_bulanan"] == 200_000

        ter_err = hitung_pph21_ter(-5000, "K/9")
        assert ter_err["status"] == "validation_error"

        dec = hitung_rekonsiliasi_desember(240_000_000, "K/1", 17_600_000, 3_600_000)
        assert dec["status"] == "ok"
        assert dec["pph21_desember"] == 1_510_000

        dtp = cek_kelayakan_dtp_2026(8_500_000, "TK/0", "13111")
        assert dtp["status"] == "ok"
        assert dtp["is_eligible_dtp"] is True
        assert dtp["pph21_ditanggung_pemerintah"] == 127_500

        with patch(
            "src.ui.mcp_tools.retrieve_legal_docs",
            return_value=[
                {
                    "citation": "[PP 58/2023 | Pasal 2 | hlm. 4]",
                    "regulasi": "PP 58/2023",
                    "pasal_terdeteksi": "Pasal 2",
                    "page": 4,
                    "retrieval_mode": "bm25_fallback",
                    "content": "Tarif efektif bulanan kategori A, B, dan C.",
                }
            ],
        ):
            pasal = cari_pasal_pph21("tarif efektif bulanan", regulasi="PP 58/2023")
        assert pasal["status"] == "ok"
        assert pasal["jumlah_hasil"] == 1
        assert cari_pasal_pph21("ab")["status"] == "validation_error"
        assert cari_pasal_pph21("tarif", regulasi="UU 99/2099")["status"] == "validation_error"

        # Pengujian parameter kalender opsional pada 2 MCP tools (tetap 6 Public MCP Tools)
        bp_cal = hitung_pph21_bukan_pegawai(
            210_000,
            is_tarif_per_hari=True,
            periode_bulan=11,
            periode_tahun=2026,
            hari_kerja_per_minggu=5,
        )
        assert bp_cal["status"] == "ok"
        assert bp_cal["jumlah_hari_kerja"] == 21
        assert bp_cal["penghasilan_bruto"] == 4_410_000
        assert bp_cal["pph21_terutang"] == 110_250
        assert bp_cal["take_home_pay_estimasi"] == 4_299_750
        assert bp_cal["periode_kalender"]["hari_kerja_efektif"] == 21
        assert bp_cal["catatan_klasifikasi_subjek"] is not None

        np_cal = hitung_pph21_pegawai_tidak_tetap(
            500_000,
            is_upah_per_hari=True,
            periode_bulan=5,
            periode_tahun=2026,
            hari_kerja_per_minggu=5,
            potong_libur_nasional=True,
        )
        assert np_cal["status"] == "ok"
        assert np_cal["jumlah_hari_kerja"] == 18
        assert np_cal["pph21_total"] == 45_000

    def test_gradio_quick_calculator_wrappers_and_public_api_visibility(self) -> None:
        md_ter, j_ter = _run_quick_ter(6_000_000, 0, "TK/0")
        assert "Rp 45.000" in md_ter and j_ter["pph21_bulanan"] == 45_000

        md_dtp, j_dtp = _run_quick_dtp(8_500_000, 0, "TK/0", "13111")
        assert "LAYAK DTP 2026" in md_dtp and j_dtp["is_eligible_dtp"] is True

        md_dec, j_dec = _run_quick_december(120_000_000, "TK/0", 2_200_000, 2_400_000, 0, 12)
        assert "Rp 680.000" in md_dec and j_dec["pph21_desember"] == 680_000

        blocks = create_gradio_blocks(
            graph_getter=lambda: None,
            rate_limiter=SlidingWindowRateLimiter(),
        )
        assert isinstance(blocks, gr.Blocks)
        public_fns = {
            dep.api_name
            for dep in blocks.fns.values()
            if getattr(dep, "api_visibility", None) == "public"
        }
        assert public_fns == {
            "hitung_pph21_ter",
            "hitung_rekonsiliasi_desember",
            "cek_kelayakan_dtp_2026",
            "hitung_pph21_pegawai_tidak_tetap",
            "hitung_pph21_bukan_pegawai",
            "cari_pasal_pph21",
        }

    def test_tax_slip_html_renderers_xss_safety_and_interactive_helpers(self) -> None:
        # 1. Tema & dropdown PTKP lengkap 8 status resmi
        theme = build_pajakai_theme()
        assert isinstance(theme, gr.themes.Base)
        assert tuple(code for _, code in PTKP_DROPDOWN_CHOICES) == VALID_PTKP_CODES

        # 2. Slip TER, DTP, & Rekonsiliasi Desember memuat komponen visual Fintech
        html_ter, _ = _run_quick_ter(10_000_000, 10_000_000, "K/0")
        assert "pajakai-slip" in html_ter and "pajakai-bar-track" in html_ter
        assert "Rp 1.800.000" in html_ter

        html_dtp, _ = _run_quick_dtp(8_500_000, 0, "TK/0", "13111")
        assert "LAYAK DTP 2026" in html_dtp and "pajakai-seg-dtp" in html_dtp

        html_dec, _ = _run_quick_december(240_000_000, "K/1", 17_600_000, 3_600_000, 0, 12)
        assert "pajakai-tier-table" in html_dec
        assert "Lapisan 1" in html_dec and "Lapisan 2" in html_dec
        assert "Rp 1.510.000" in html_dec

        # 3. Proteksi XSS pada kartu peringatan validasi & input KLU tidak terdaftar
        xss_payload = "<script>alert(1)</script>"
        err_html, _ = _run_quick_ter(10_000_000, 0, xss_payload)
        assert "<script>" not in err_html
        dtp_xss_html, _ = _run_quick_dtp(8_500_000, 0, "TK/0", xss_payload)
        assert "<script>" not in dtp_xss_html

        # 4. Helper interaktif: KLU click-to-pick, starter prompt, readout, & AI handoff
        klu_evt = SimpleNamespace(row_value=["55110", "Pariwisata", "Hotel"], value="Hotel")
        assert _pick_klu_from_table(klu_evt) == "55110"

        starter_evt = SimpleNamespace(value={"display_text": "Kartu", "text": "Simulasi K/0"})
        assert _extract_starter_prompt(starter_evt) == "Simulasi K/0"

        assert "Rp 20.000.000" in _format_ter_readout(10_000_000, 10_000_000)
        xss_readout = _format_dtp_readout(8_500_000, 0, "<img src=x onerror=alert(1)>")
        assert "<img" not in xss_readout
        assert "&lt;img" in xss_readout
        assert "13111" in _format_dtp_readout(8_500_000, 0, "13111")
        assert "Rp 240.000.000" in _format_dec_readout(240_000_000, 17_600_000, 12)
        assert cari_pasal_pph21("x" * 301)["status"] == "validation_error"

        assert "K/0" in _build_ter_handoff_prompt(10_000_000, 5_000_000, "K/0")
        assert "55110" in _build_dtp_handoff_prompt(8_500_000, 0, "TK/0", "55110")
        assert "Rp 240.000.000" in _build_dec_handoff_prompt(
            240_000_000, "K/1", 17_600_000, 3_600_000, 0, 12
        )

    def test_chat_history_upsert_search_restore_delete_and_pii_redaction(self) -> None:
        # 1. Simpan sesi pertama yang memuat metadata accordion & contoh PII/secret tak sengaja
        msgs_1 = [
            gr.ChatMessage(
                role="user",
                content=(
                    "Gaji Rp 10.000.000 TK/0, NIK 3201012345670001 "
                    "key AIzaSyLeakedInChatHistory99999"
                ),
            ),
            gr.ChatMessage(
                role="assistant",
                content="- 🧭 Klasifikasi Niat",
                metadata={"title": "✅ Selesai diverifikasi", "status": "done", "duration": 1.2},
            ),
            gr.ChatMessage(
                role="assistant",
                content="Potongan PPh 21 Anda Rp 200.000 (PP 58/2023).",
            ),
        ]
        sessions = upsert_session(
            [],
            thread_id="tid-1",
            messages=msgs_1,
            first_user_message=str(msgs_1[0].content),
            now_label="27 Nov · 14:00",
        )
        assert len(sessions) == 1
        raw_dump = str(sessions)
        assert "3201012345670001" not in raw_dump
        assert "AIzaSyLeakedInChatHistory99999" not in raw_dump
        assert "Rp 10.000.000" in raw_dump
        assert sessions[0]["turn_count"] == 1

        # 2. Tambah sesi kedua -> sesi terbaru naik ke paling atas
        msgs_2 = [
            gr.ChatMessage(role="user", content="Cek DTP 2026 untuk KLU 13111 gaji 8,5 juta"),
            gr.ChatMessage(role="assistant", content="Layak insentif DTP 2026 (PMK 105/2025)."),
        ]
        sessions = upsert_session(
            sessions,
            thread_id="tid-2",
            messages=msgs_2,
            now_label="27 Nov · 14:05",
        )
        assert [s["thread_id"] for s in sessions] == ["tid-2", "tid-1"]

        # 3. Pencarian riwayat berdasarkan kata kunci KLU & pemulihan sesi ke ChatMessage
        assert len(filter_sessions(sessions, "13111")) == 1
        choices = build_history_radio_choices(sessions, "")
        assert [tid for _, tid in choices] == ["tid-2", "tid-1"]

        _, restored, restored_tid, lbl = _select_history_session("tid-1", sessions)
        assert restored_tid == "tid-1"
        assert len(restored) == 3
        assert restored[1].metadata.get("status") == "done"
        assert "tid-1"[:5] in lbl

        # 4. Hapus satu sesi & bersihkan seluruh riwayat + batas MAX_SAVED_SESSIONS
        rem, next_msgs, next_tid, *_ = _delete_active_session("tid-2", "tid-2", sessions, "")
        assert [s["thread_id"] for s in rem] == ["tid-1"]
        assert next_tid == "tid-1"
        assert len(next_msgs) == 3

        cleared, empty_msgs, *_ = _clear_all_history_sessions()
        assert cleared == []
        assert empty_msgs == []
        assert normalize_sessions("corrupted") == []

        many = [{"thread_id": f"t-{i}", "title": f"Sesi {i}", "messages": []} for i in range(45)]
        assert len(normalize_sessions(many)) == MAX_SAVED_SESSIONS
        assert deserialize_chat_messages([{"role": "user", "content": "Halo"}])[0].role == "user"

    def test_local_bm25_works_offline_without_google_api_key(self) -> None:
        # Pastikan mode lokal membaca legal_chunks.json secara offline meski GOOGLE_API_KEY kosong
        docs = retrieve_legal_docs("tarif efektif bulanan PP 58/2023", k=3, backend="local")
        pasal_res = cari_pasal_pph21("biaya jabatan Desember", regulasi="PMK 168/2023")

        assert len(docs) >= 1
        assert docs[0]["retrieval_mode"] == "local_bm25"
        assert pasal_res["status"] == "ok"
        assert pasal_res["jumlah_hasil"] >= 1
        assert all(item["regulasi"] == "PMK 168/2023" for item in pasal_res["hasil"])

    def test_mcp_docstrings_match_actual_return_keys(self) -> None:
        ter = hitung_pph21_ter(10_000_000, "TK/0")
        ter_doc = hitung_pph21_ter.__doc__ or ""
        for key in ("tarif_ter_persen", "pph21_bulanan", "take_home_pay_estimasi", "dasar_hukum"):
            assert key in ter
            assert key in ter_doc

        dec = hitung_rekonsiliasi_desember(240_000_000, "K/1", 17_600_000, 3_600_000)
        dec_doc = hitung_rekonsiliasi_desember.__doc__ or ""
        for key in (
            "penghasilan_neto_tahunan",
            "pkp_tahunan",
            "pph21_desember",
            "breakdown_lapisan",
        ):
            assert key in dec
            assert key in dec_doc

        dtp = cek_kelayakan_dtp_2026(8_500_000, "TK/0", "13111")
        dtp_doc = cek_kelayakan_dtp_2026.__doc__ or ""
        for key in ("is_eligible_dtp", "pph21_ditanggung_pemerintah", "take_home_pay_bersih"):
            assert key in dtp
            assert key in dtp_doc

        ptt = hitung_pph21_pegawai_tidak_tetap(210_000, 1, True)
        ptt_doc = hitung_pph21_pegawai_tidak_tetap.__doc__ or ""
        assert ptt["status"] == "ok" and ptt["pph21_per_hari"] == 0
        for key in ("rata_rata_bruto_harian", "skema_tarif", "pph21_per_hari", "pph21_total"):
            assert key in ptt
            assert key in ptt_doc

        bp = hitung_pph21_bukan_pegawai(7_000_000)
        bp_doc = hitung_pph21_bukan_pegawai.__doc__ or ""
        assert bp["status"] == "ok" and bp["pph21_terutang"] == 175_000
        for key in ("bruto_dasar", "dpp_50_persen", "pph21_terutang", "tarif_efektif_persen"):
            assert key in bp
            assert key in bp_doc

        # Sub-Tab 4 quick panel & handoff prompt (Pegawai Tidak Tetap & Bukan Pegawai)
        ro_d, slip_d, json_d, *_ = _run_quick_flex_panel("harian", 210_000, 1, 0, False)
        assert "Rp 210.000" in ro_d
        assert "TER Harian" in slip_d
        assert json_d["pph21_per_hari"] == 0

        ro_b, slip_b, json_b, *_ = _run_quick_flex_panel("bukan_pegawai", 7_000_000, 1, 0, False)
        assert "50% × Pasal 17" in ro_b
        assert "Rp 175.000" in slip_b
        assert json_b["pph21_terutang"] == 175_000
        bp_handoff = _build_flex_handoff_prompt("bukan_pegawai", 7_000_000, 1, 0, False)
        assert "Bukan Pegawai" in bp_handoff
        assert "borongan" in _build_flex_handoff_prompt("borongan", 15_000_000, 5, 0, False)

        # Sub-Tab 4 mode Kalender Bulan (Freelancer 210 rb/hr, 5 hr/mgg, November 2026)
        ro_cal, slip_cal, json_cal, *_ = _run_quick_flex_panel(
            "bukan_pegawai", 210_000, 1, 0, False, True, 11, 2026, 5, False
        )
        assert "21 hari kerja" in ro_cal
        assert "Rp 4.410.000" in ro_cal
        assert "Rp 110.250" in slip_cal
        assert "Catatan Klasifikasi Subjek" in slip_cal
        assert json_cal["jumlah_hari_kerja"] == 21
        assert json_cal["pph21_terutang"] == 110_250
        cal_handoff = _build_flex_handoff_prompt(
            "bukan_pegawai", 210_000, 1, 0, False, True, 11, 2026, 5, False
        )
        assert "November 2026" in cal_handoff and "5 hari kerja" in cal_handoff

    def test_markdown_and_latex_math_formatting_preserves_currency_and_code(self) -> None:
        # 1. Konfigurasi delimiter KaTeX hanya memakai delimiter non-ambigu (tanpa '$' tunggal)
        delims = {(d["left"], d["right"], d["display"]) for d in CHATBOT_LATEX_DELIMITERS}
        assert ("$$", "$$", True) in delims
        assert (r"\[", r"\]", True) in delims
        assert (r"\(", r"\)", False) in delims
        assert ("$", "$", False) not in delims

        # 2. Display math multiline dirapatkan & inline $...$ dikonversi ke \(...\)
        raw = (
            "Rincian perhitungan:\n"
            "\\[\n\\text{PPh 21} = 10.000.000 \\times 2\\% = 200.000\n\\]\n"
            "Batas DTP $\\le \\text{Rp } 10.000.000$ dan gaji $1,500 bonus $500 "
            "serta kode `$100 * 2`."
        )
        formatted = format_markdown_for_ui(raw)
        assert r"$$\text{PPh 21} = 10.000.000 \times 2\% = 200.000$$" in formatted
        assert r"\(\le \text{Rp } 10.000.000\)" in formatted
        # Nominal mata uang dolar tetap bersih tanpa backslash yang merusak renderer Gradio 6
        assert "gaji $1,500 bonus $500" in formatted
        # Inline code tetap utuh tidak disentuh
        assert "`$100 * 2`" in formatted

        # 3. Operator tunggal seperti '$-$', '$\to$', '$\times$' menjadi teks/Unicode bersih
        thp = format_markdown_for_ui(
            "Estimasi Take-Home Pay: Rp 20.000.000 $-$ Rp 1.800.000 = Rp 18.200.000\n"
            r"Status **TK/0** $\to$ TER A (Rp 10.000.000 $\times$ 2%)"
        )
        assert "Rp 20.000.000 - Rp 1.800.000 = Rp 18.200.000" in thp
        assert "Status **TK/0** → TER A (Rp 10.000.000 × 2%)" in thp
        assert "$" not in thp

        # 4. Artefak riwayat lama '\$-\ $' juga dipulihkan otomatis & transformasi idempoten
        assert (
            format_markdown_for_ui(r"Rp 20.000.000 \$-\$ Rp 1.800.000")
            == "Rp 20.000.000 - Rp 1.800.000"
        )
        assert format_markdown_for_ui(formatted) == formatted

        # 5. Campuran nominal dolar + rumus LaTeX & aritmetika sebaris tetap akurat
        mixed_cmd = format_markdown_for_ui(r"Gaji $1,500 dengan rumus $10 \times 2 = 20$.")
        assert mixed_cmd == r"Gaji $1,500 dengan rumus \(10 \times 2 = 20\)."
        mixed_var = format_markdown_for_ui("Gaji $1,500 dengan rumus $x - y = z$.")
        assert mixed_var == r"Gaji $1,500 dengan rumus \(x - y = z\)."
        usd_math = format_markdown_for_ui("Selisih $1,500 - $500 = $1,000.")
        assert usd_math == "Selisih $1,500 - $500 = $1,000."

    def test_build_mcp_snippet_json_formats_local_and_production_urls(self) -> None:
        from src.ui.theme import build_mcp_snippet_json

        local_snippet = build_mcp_snippet_json("http://127.0.0.1:8000/")
        prod_snippet = build_mcp_snippet_json(
            "https://pajakai-copilot-708194695936.asia-east1.run.app/"
        )
        assert '"url": "http://127.0.0.1:8000/gradio_api/mcp/"' in local_snippet
        assert (
            '"url": "https://pajakai-copilot-708194695936.asia-east1.run.app/gradio_api/mcp/"'
            in prod_snippet
        )

    def test_browser_state_uses_deterministic_secret_and_hydrates_on_change(self) -> None:
        import gradio as gr

        from src.ui.gradio_app import create_gradio_blocks

        blocks_a = create_gradio_blocks(
            graph_getter=lambda: None,
            rate_limiter=SlidingWindowRateLimiter(),
            enable_queue=False,
        )
        blocks_b = create_gradio_blocks(
            graph_getter=lambda: None,
            rate_limiter=SlidingWindowRateLimiter(),
            enable_queue=False,
        )

        bs_a = [c for c in blocks_a.blocks.values() if isinstance(c, gr.BrowserState)]
        bs_b = [c for c in blocks_b.blocks.values() if isinstance(c, gr.BrowserState)]
        assert len(bs_a) == 1
        assert len(bs_b) == 1
        assert bs_a[0].storage_key == "pajakai_chat_history_v1"
        # Kunci enkripsi wajib deterministik lintas restart/redeploy Cloud Run
        assert bs_a[0].secret == bs_b[0].secret
        assert bs_a[0].secret == "pajakai-copilot-history-secret-v1"

        # Verifikasi aturan CSS push-layout sidebar bebas overlap & composer tidak auto-scroll
        from pydantic import SecretStr

        from src.config import get_settings
        from src.ui.theme import LAYOUT_HEAD_HTML

        settings = get_settings()
        assert isinstance(settings.browser_state_secret, SecretStr)
        assert settings.browser_state_secret.get_secret_value() not in repr(settings)

        assert "--pajakai-sidebar-w:" in LAYOUT_HEAD_HTML
        assert ".sidebar-parent:has(.sidebar.open:not(.right))" in LAYOUT_HEAD_HTML
        assert "padding-left: var(--pajakai-sidebar-w) !important;" in LAYOUT_HEAD_HTML
        assert "@media (max-width: 1120px)" in LAYOUT_HEAD_HTML
        assert "@media (max-width: 719px)" in LAYOUT_HEAD_HTML
        assert "100vw" not in LAYOUT_HEAD_HTML
        composers = [
            c
            for c in blocks_a.blocks.values()
            if isinstance(c, gr.Textbox) and "pajakai-composer" in (c.elem_classes or [])
        ]
        assert len(composers) == 1
        assert composers[0].autofocus is False

        # Pastikan _build_history_panel_updates terikat pada demo.load DAN sessions_state.change
        history_fns = [
            fn
            for fn in blocks_a.fns.values()
            if getattr(fn.fn, "__name__", "") == "_build_history_panel_updates"
        ]
        all_triggers = {
            (t[0], t[1]) if isinstance(t, tuple) else (t.block._id, t.event_name)
            for fn in history_fns
            for t in fn.targets
        }
        assert (blocks_a._id, "load") in all_triggers
        assert (bs_a[0]._id, "change") in all_triggers

        # Pastikan public MCP tools tepat 6 (tidak ada kebocoran event internal UI ke MCP)
        public_fns = sorted(
            fn.api_name
            for fn in blocks_a.fns.values()
            if getattr(fn, "api_visibility", None) == "public"
        )
        assert public_fns == [
            "cari_pasal_pph21",
            "cek_kelayakan_dtp_2026",
            "hitung_pph21_bukan_pegawai",
            "hitung_pph21_pegawai_tidak_tetap",
            "hitung_pph21_ter",
            "hitung_rekonsiliasi_desember",
        ]


class TestFastAPIHybridEndpoints:
    """Pengujian endpoint FastAPI /health (alias /healthz), POST /api/v1/chat, & HTTP 429/400."""

    async def test_health_chat_json_sse_and_429_rate_limit(self) -> None:
        class _StubGraph:
            async def ainvoke(self, inputs: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {
                    "final_answer": "Potongan PPh 21 Anda Rp 45.000 (PP 58/2023).",
                    "router_decision": RouterDecision(intent="tax_calculation"),
                    "calculation_result": {"calc_type": "ter_monthly", "pph21_bulanan": 45_000},
                    "retrieved_legal_docs": [{"citation": "[PP 58/2023 | Pasal 2 | hlm. 4]"}],
                    "node_trajectory": ["router_node", "code_delegation_node", "finalize_node"],
                }

            async def astream(self, inputs: dict[str, Any], **_: Any):
                yield {"type": "custom", "data": {"node": "router_node", "status": "Routing..."}}
                yield {
                    "type": "updates",
                    "data": {
                        "fx_api_node": {"node_trajectory": ["fx_api_node_skipped"]},
                        "finalize_node": {
                            "final_answer": "Potongan PPh 21 Anda Rp 45.000 (PP 58/2023).",
                            "node_trajectory": ["finalize_node"],
                        },
                    },
                }

        limiter = SlidingWindowRateLimiter(window_seconds=3600)
        app = create_app(custom_graph=_StubGraph(), custom_rate_limiter=limiter, mount_ui=False)
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Readiness probe /health (dan alias internal /healthz)
            r_health = await client.get("/health")
            assert r_health.status_code == 200
            h_data = r_health.json()
            assert h_data["status"] == "ok"
            assert h_data["ter_rows"] == 125
            assert h_data["ter_daily_rows"] == 2
            assert h_data["klu_rows"] == 133
            assert h_data["vector_store_ok"] is True
            assert h_data["vector_chunks"] >= 300
            assert (await client.get("/healthz")).status_code == 200

            # 2. POST /api/v1/chat (JSON)
            r_chat = await client.post(
                "/api/v1/chat",
                json={"message": "Gaji 6 juta TK/0", "thread_id": "t-api-1", "stream": False},
            )
            assert r_chat.status_code == 200
            c_data = r_chat.json()
            assert c_data["thread_id"] == "t-api-1"
            assert c_data["calculation_result"]["pph21_bulanan"] == 45_000

            # 3. POST /api/v1/chat (SSE stream=True) — trajectory konsisten dengan JSON
            r_sse = await client.post(
                "/api/v1/chat",
                json={"message": "Gaji 6 juta TK/0", "stream": True},
            )
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers.get("content-type", "")
            assert '"type": "status"' in r_sse.text
            assert '"fx_api_node_skipped"' in r_sse.text
            assert "data: [DONE]" in r_sse.text

            # 4. Habiskan sisa kuota hingga hit ke-15, lalu pastikan hit ke-16 ditolak HTTP 429
            for _ in range(13):
                ok_res = await client.post("/api/v1/chat", json={"message": "Uji kuota"})
                assert ok_res.status_code == 200

            r_429 = await client.post("/api/v1/chat", json={"message": "Hit ke-16"})
            assert r_429.status_code == 429
            assert int(r_429.headers.get("retry-after", "0")) > 0

            # 5. Dengan header BYOK valid, kuota dilonggarkan ke 60 req/jam -> kembali 200 OK!
            r_byok = await client.post(
                "/api/v1/chat",
                json={"message": "Lanjut dengan BYOK"},
                headers={"X-Google-Api-Key": "AIzaSyValidLengthUserProvidedKey123"},
            )
            assert r_byok.status_code == 200
            assert r_byok.headers.get("x-content-type-options") == "nosniff"
            assert r_byok.headers.get("x-frame-options") == "DENY"
            assert r_byok.headers.get("cache-control") == "no-store"

    async def test_malformed_byok_header_returns_400_without_consuming_demo_quota(self) -> None:
        from src.ui.gradio_app import _save_byok_session

        # UI Gradio memberi peringatan jelas bila pengguna mengetik format kunci salah
        state, g_box, q_box, status_md = _save_byok_session("invalid-key-123", "")
        assert state == {}
        assert g_box == "" and q_box == ""
        assert "tidak valid" in status_md.lower()

        # REST API menolak header BYOK salah format dengan HTTP 400 tanpa mengonsumsi kuota demo
        class _StubGraph:
            async def ainvoke(self, inputs: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"final_answer": "OK", "router_decision": RouterDecision(intent="legal_qa")}

        global_limiter = GlobalBudgetRateLimiter(hourly_limit=1, daily_limit=1)
        app = create_app(
            custom_graph=_StubGraph(),
            custom_rate_limiter=SlidingWindowRateLimiter(window_seconds=3600),
            custom_global_limiter=global_limiter,
            mount_ui=False,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            bad = await client.post(
                "/api/v1/chat",
                json={"message": "Cek PPh 21"},
                headers={"X-Google-Api-Key": "not-a-valid-key"},
            )
            assert bad.status_code == 400
            # Kuota demo global (limit=1) harus masih utuh -> permintaan normal berikutnya 200 OK
            ok = await client.post("/api/v1/chat", json={"message": "Cek PPh 21"})
            assert ok.status_code == 200

    async def test_security_middleware_413_thread_validation_and_global_demo_cap(self) -> None:
        class _StubGraph:
            async def ainvoke(self, inputs: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {
                    "final_answer": "OK",
                    "router_decision": RouterDecision(intent="legal_qa"),
                    "node_trajectory": ["router_node", "finalize_node"],
                }

        app = create_app(
            custom_graph=_StubGraph(),
            custom_rate_limiter=SlidingWindowRateLimiter(window_seconds=3600),
            custom_global_limiter=GlobalBudgetRateLimiter(hourly_limit=1, daily_limit=1),
            mount_ui=False,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Payload > 64 KB pada /api/v1/chat wajib ditolak HTTP 413
            oversized = await client.post(
                "/api/v1/chat",
                content=("{" + '"message":"' + ("A" * 70_000) + '"}').encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert oversized.status_code == 413
            assert oversized.headers.get("x-content-type-options") == "nosniff"

            # 2. thread_id lemah/ilegal (<6 char atau karakter berbahaya) ditolak HTTP 422
            bad_tid = await client.post(
                "/api/v1/chat",
                json={"message": "Halo", "thread_id": "1"},
            )
            assert bad_tid.status_code == 422

            # 3. Kuota global demo = 1 -> permintaan ke-1 lolos, ke-2 diblokir 429,
            #    tetapi pengguna BYOK tetap boleh masuk 200 OK!
            first = await client.post("/api/v1/chat", json={"message": "Hit global pertama"})
            assert first.status_code == 200
            second = await client.post("/api/v1/chat", json={"message": "Hit global kedua"})
            assert second.status_code == 429
            byok_ok = await client.post(
                "/api/v1/chat",
                json={"message": "BYOK melewati kuota global server"},
                headers={"X-Google-Api-Key": "AIzaSyValidUserByokKeyForGlobalTest1"},
            )
            assert byok_ok.status_code == 200
