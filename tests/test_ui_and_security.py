"""Unit & integration test Fase 4: Rate Limiter, BYOK Zero-Leak, MCP Tools, FastAPI, & Gradio."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import gradio as gr
import httpx
from langchain_core.messages import AIMessage

from src.graph.observability import anonymize_payload
from src.graph.workflow import build_pajak_graph, open_checkpointer, run_agent_turn
from src.rag.vector_store import load_vector_store, retrieve_legal_docs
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
    _build_ter_handoff_prompt,
    _clear_all_history_sessions,
    _clear_byok_session,
    _delete_active_session,
    _extract_starter_prompt,
    _format_dec_readout,
    _format_dtp_readout,
    _format_ter_readout,
    _pick_klu_from_table,
    _run_quick_december,
    _run_quick_dtp,
    _run_quick_ter,
    _save_byok_session,
    _select_history_session,
    create_gradio_blocks,
)
from src.ui.mcp_tools import (
    cari_pasal_pph21,
    cek_kelayakan_dtp_2026,
    hitung_pph21_ter,
    hitung_rekonsiliasi_desember,
)
from src.ui.rate_limiter import (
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


class _FakeStructured:
    def __init__(self, item: Any) -> None:
        self._item = item

    async def ainvoke(self, messages: Any, config: Any = None) -> Any:
        return self._item


class _FakeLLM:
    def __init__(self, answer: str, decision: RouterDecision, audit: ReflectionAudit) -> None:
        self._answer = answer
        self._decision = decision
        self._audit = audit

    def with_structured_output(self, schema: type, **_: Any) -> _FakeStructured:
        if schema is RouterDecision:
            return _FakeStructured(self._decision)
        return _FakeStructured(self._audit)

    async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
        return AIMessage(content=self._answer)


class TestSlidingWindowRateLimiterAndIPExtraction:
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

    def test_extract_client_ip_proxy_awareness(self) -> None:
        fake_req = SimpleNamespace(
            headers={"x-forwarded-for": "198.51.100.7, 10.0.0.1"},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        # Secara default (trust_proxy=False) tidak boleh tertipu spoof header X-Forwarded-For
        assert extract_client_ip(fake_req, trust_proxy=False) == "127.0.0.1"
        # Saat di belakang Cloud Run / Railway (trust_proxy=True), ambil IP klien pertama
        assert extract_client_ip(fake_req, trust_proxy=True) == "198.51.100.7"


class TestBYOKZeroLeakGuarantee:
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

        # Kunci terlalu pendek diabaikan
        assert build_api_key_overrides("short", "   ") is None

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
        fake_llm = _FakeLLM(
            "Estimasi PPh 21 Anda Rp 45.000 sesuai PP 58/2023 dan PMK 168/2023.",
            decision,
            audit,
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
        assert "13111" in _format_dtp_readout(8_500_000, 0, "13111")
        assert "Rp 240.000.000" in _format_dec_readout(240_000_000, 17_600_000, 12)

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

    def test_bm25_fallback_works_without_google_api_key(self) -> None:
        # Pastikan fallback BM25 membaca index.pkl secara offline meski GOOGLE_API_KEY tidak ada
        load_vector_store.cache_clear()
        with patch(
            "src.rag.vector_store.get_embeddings",
            side_effect=ValueError("API key required for Gemini Developer API"),
        ):
            docs = retrieve_legal_docs("tarif efektif bulanan PP 58/2023", k=3)
            pasal_res = cari_pasal_pph21("biaya jabatan Desember", regulasi="PMK 168/2023")

        assert len(docs) >= 1
        assert docs[0]["retrieval_mode"] == "bm25_fallback"
        assert pasal_res["status"] == "ok"
        assert pasal_res["jumlah_hasil"] >= 1
        assert all(item["regulasi"] == "PMK 168/2023" for item in pasal_res["hasil"])
        load_vector_store.cache_clear()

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

    def test_markdown_and_latex_math_formatting_preserves_currency_and_code(self) -> None:
        # 1. Konfigurasi delimiter KaTeX mendukung $$, \[...\], \(...\), dan $...$
        delims = {(d["left"], d["right"], d["display"]) for d in CHATBOT_LATEX_DELIMITERS}
        assert ("$$", "$$", True) in delims
        assert (r"\[", r"\]", True) in delims
        assert (r"\(", r"\)", False) in delims
        assert ("$", "$", False) in delims

        # 2. Display math multiline dirapatkan agar tidak rusak oleh line_breaks=True
        raw = (
            "Rincian perhitungan:\n"
            "\\[\n\\text{PPh 21} = 10.000.000 \\times 2\\% = 200.000\n\\]\n"
            "Batas DTP $\\le \\text{Rp } 10.000.000$ dan gaji $1,500 bonus $500 "
            "serta kode `$100 * 2`."
        )
        formatted = format_markdown_for_ui(raw)
        assert r"$$\text{PPh 21} = 10.000.000 \times 2\% = 200.000$$" in formatted
        assert r"$\le \text{Rp } 10.000.000$" in formatted
        # Simbol mata uang dolar di luar rumus aman di-escape agar tidak dibajak KaTeX
        assert r"\$1,500 bonus \$500" in formatted
        # Inline code tetap utuh tidak disentuh
        assert "`$100 * 2`" in formatted

        # 3. Satu simbol mata uang dolar diikuti rumus LaTeX pada baris yang sama tetap akurat
        mixed = format_markdown_for_ui(r"Gaji $1,500 dengan rumus $10 \times 2 = 20$.")
        assert mixed == r"Gaji \$1,500 dengan rumus $10 \times 2 = 20$."


class TestFastAPIHybridEndpoints:
    async def test_healthz_chat_json_sse_and_429_rate_limit(self) -> None:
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
                        "finalize_node": {
                            "final_answer": "Potongan PPh 21 Anda Rp 45.000 (PP 58/2023)."
                        }
                    },
                }

        limiter = SlidingWindowRateLimiter(window_seconds=3600)
        app = create_app(custom_graph=_StubGraph(), custom_rate_limiter=limiter, mount_ui=False)
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Readiness probe /healthz
            r_health = await client.get("/healthz")
            assert r_health.status_code == 200
            h_data = r_health.json()
            assert h_data["status"] == "ok"
            assert h_data["ter_rows"] == 125
            assert h_data["klu_rows"] == 133
            assert h_data["faiss_ok"] is True

            # 2. POST /api/v1/chat (JSON)
            r_chat = await client.post(
                "/api/v1/chat",
                json={"message": "Gaji 6 juta TK/0", "thread_id": "t-api-1", "stream": False},
            )
            assert r_chat.status_code == 200
            c_data = r_chat.json()
            assert c_data["thread_id"] == "t-api-1"
            assert c_data["calculation_result"]["pph21_bulanan"] == 45_000

            # 3. POST /api/v1/chat (SSE stream=True)
            r_sse = await client.post(
                "/api/v1/chat",
                json={"message": "Gaji 6 juta TK/0", "stream": True},
            )
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers.get("content-type", "")
            assert '"type": "status"' in r_sse.text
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
