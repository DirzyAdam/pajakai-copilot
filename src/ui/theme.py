"""Sistem desain visual PajakAI Copilot: tema Gradio 6.32, CSS adaptif, & kartu Slip Pajak."""

from __future__ import annotations

import html
import re
from typing import Any

import gradio as gr

# Hanya gunakan delimiter LaTeX yang tidak ambigu ($$, \[...\], \(...\)) di frontend Gradio 6.
# Delimiter tunggal '$' sengaja dinonaktifkan di frontend karena preprocessor Gradio 6 tidak
# mengenali escape '\$' sehingga dapat membajak nominal dolar atau operator tunggal seperti '$-$'.
# Semua inline math '$...$' yang sah tetap didukung penuh dengan dikonversi ke '\(...\)' oleh
# format_markdown_for_ui() sebelum dikirim ke gr.Chatbot.
CHATBOT_LATEX_DELIMITERS: list[dict[str, str | bool]] = [
    {"left": "$$", "right": "$$", "display": True},
    {"left": r"\[", "right": r"\]", "display": True},
    {"left": r"\(", "right": r"\)", "display": False},
]

PTKP_DROPDOWN_CHOICES: list[tuple[str, str]] = [
    ("TK/0 — Lajang, 0 Tanggungan (TER A · PTKP Rp 54 jt)", "TK/0"),
    ("TK/1 — Lajang, 1 Tanggungan (TER A · PTKP Rp 58,5 jt)", "TK/1"),
    ("TK/2 — Lajang, 2 Tanggungan (TER B · PTKP Rp 63 jt)", "TK/2"),
    ("TK/3 — Lajang, 3 Tanggungan (TER B · PTKP Rp 67,5 jt)", "TK/3"),
    ("K/0 — Kawin, 0 Tanggungan (TER A · PTKP Rp 58,5 jt)", "K/0"),
    ("K/1 — Kawin, 1 Tanggungan (TER B · PTKP Rp 63 jt)", "K/1"),
    ("K/2 — Kawin, 2 Tanggungan (TER B · PTKP Rp 67,5 jt)", "K/2"),
    ("K/3 — Kawin, 3 Tanggungan (TER C · PTKP Rp 72 jt)", "K/3"),
]

NODE_DISPLAY_META: dict[str, tuple[str, str]] = {
    "router_node": ("🧭", "Klasifikasi Niat & Parameter"),
    "out_of_scope_node": ("🚧", "Filter Cakupan & Keamanan"),
    "clarify_node": ("💬", "Klarifikasi Parameter Kurang"),
    "legal_rag_node": ("📚", "Pencarian Pasal Regulasi"),
    "semantic_rag_node": ("📚", "Pencarian Pasal Regulasi"),
    "sql_lookup_node": ("🗄️", "Verifikasi Tarif Resmi SQLite"),
    "fx_api_node": ("💱", "Konversi Kurs Valas Live (ECB)"),
    "code_delegation_node": ("🧮", "Kalkulasi Presisi Python"),
    "synthesizer_node": ("✍️", "Penyusunan Penjelasan & Sitasi"),
    "reflector_node": ("🛡️", "Audit Angka & Sitasi Pasal"),
    "finalize_node": ("✅", "Finalisasi Jawaban"),
}

def build_mcp_snippet_json(base_url: str = "http://127.0.0.1:8000") -> str:
    """Bangun konfigurasi JSON MCP Server siap salin sesuai base URL lingkungan aktif."""
    clean_base = base_url.rstrip("/")
    return (
        "{\n"
        '  "mcpServers": {\n'
        '    "pajakai-copilot": {\n'
        f'      "url": "{clean_base}/gradio_api/mcp/"\n'
        "    }\n"
        "  }\n"
        "}"
    )


HERO_HEADER_HTML = """
<div class="pajakai-hero">
  <div class="pajakai-brand">
    <div class="pajakai-logo" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor"
           stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 2L4 5v6c0 5.25 3.4 10.15 8 11.5 4.6-1.35 8-6.25 8-11.5V5l-8-3z"/>
        <path d="M9 12l2 2 4-4"/>
      </svg>
    </div>
    <div class="pajakai-brand-text">
      <div class="pajakai-title-row">
        <span class="pajakai-title">PajakAI Copilot</span>
        <span class="pajakai-pill-live">PPh 21 Agentic</span>
      </div>
      <div class="pajakai-subtitle">
        Simulasi &amp; Verifikasi PPh 21 (Tetap, Tidak Tetap, &amp; Freelancer) ·
        Kalkulasi Python Deterministik (0% Error)
      </div>
    </div>
  </div>
  <div class="pajakai-reg-pills">
    <span class="pajakai-reg-pill">PP 58/2023</span>
    <span class="pajakai-reg-pill">PMK 168/2023</span>
    <span class="pajakai-reg-pill">PMK 105/2025</span>
  </div>
</div>
"""

DISCLAIMER_STRIP_HTML = """
<div class="pajakai-privacy-strip">
  <span class="pajakai-privacy-icon">⚠️</span>
  <span>
    <strong>Simulasi Edukatif:</strong> Berdasarkan regulasi publik PP 58/2023, PMK 168/2023, &amp;
    PMK 105/2025 — bukan nasihat pajak resmi yang mengikat.
    <strong>Dilarang memasukkan NIK, NPWP, nama lengkap, atau data pribadi asli.</strong>
  </span>
</div>
"""

CHAT_WELCOME_PLACEHOLDER_HTML = """
<div class="pajakai-welcome">
  <div class="pajakai-welcome-icon" aria-hidden="true">
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor"
         stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
      <rect x="4" y="2" width="16" height="20" rx="3"/>
      <line x1="8" y1="6" x2="16" y2="6"/>
      <line x1="8" y1="11" x2="10" y2="11"/>
      <line x1="14" y1="11" x2="16" y2="11"/>
      <line x1="8" y1="15" x2="10" y2="15"/>
      <line x1="14" y1="15" x2="16" y2="15"/>
    </svg>
  </div>
  <h2 class="pajakai-welcome-title">Tanya atau Simulasikan PPh 21 Anda</h2>
  <p class="pajakai-welcome-sub">
    Ditenagai LangGraph + Hybrid RAG (SQLite &amp; Neon pgvector) + Kalkulator Python presisi
    <code>Decimal</code> dengan sitasi pasal teraudit.
  </p>
  <div class="pajakai-cap-row">
    <span class="pajakai-cap">📊 TER Bulanan &amp; THR</span>
    <span class="pajakai-cap">🧑‍💻 Pekerja Lepas &amp; Freelancer</span>
    <span class="pajakai-cap">💱 Gaji Valas (USD/SGD/EUR)</span>
    <span class="pajakai-cap">🏭 Cek Insentif DTP 2026</span>
    <span class="pajakai-cap">📖 Verifikasi Pasal Resmi</span>
  </div>
  <div class="pajakai-welcome-cue">Pilih skenario cepat di bawah atau ketik pertanyaan Anda ↓</div>
</div>
"""

LAYOUT_HEAD_HTML = """
<style id="pajakai-layout-css">
/* === Tata Letak Push-Sidebar Responsif di <head> (Bebas Bug Scoping @media Gradio 6) === */
:root {
    --pajakai-sidebar-w: 300px;
}
body .gradio-container {
    max-width: 100% !important;
    width: 100% !important;
    margin: 0 !important;
    padding: 0 !important;
    box-sizing: border-box !important;
    overflow-x: clip !important;
}
body .gradio-container > .main,
body .gradio-container > .main.fillable {
    max-width: 100% !important;
    width: 100% !important;
    padding: 0 !important;
    margin: 0 !important;
    box-sizing: border-box !important;
}
body .gradio-container .sidebar:not(.right) {
    width: var(--pajakai-sidebar-w) !important;
    left: calc(var(--pajakai-sidebar-w) * -1) !important;
    border-right: 1px solid var(--border-color-primary) !important;
    box-sizing: border-box !important;
}
body .gradio-container .sidebar.open:not(.right) .toggle-button {
    right: 10px !important;
    top: 10px !important;
    border-radius: 8px !important;
    border: 1px solid var(--border-color-primary) !important;
    box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08) !important;
}
body .gradio-container .sidebar .sidebar-content {
    padding: 16px 14px 22px !important;
    overflow-x: hidden !important;
    box-sizing: border-box !important;
}
body .gradio-container .sidebar .label-wrap {
    white-space: normal !important;
    text-align: left !important;
    align-items: center !important;
    gap: 6px !important;
    overflow: hidden !important;
}
body .gradio-container .sidebar .label-wrap span {
    overflow-wrap: anywhere !important;
    line-height: 1.35 !important;
}
body .gradio-container .sidebar .block {
    overflow-x: hidden !important;
}
body.dark .gradio-container .pajakai-history-list label.selected,
body.dark .gradio-container .pajakai-history-list label.selected span {
    color: #d1fae5 !important;
}
body .gradio-container .sidebar-parent {
    width: 100% !important;
    box-sizing: border-box !important;
    padding-left: 0 !important;
    padding-right: 0 !important;
}
body .gradio-container .sidebar-parent:has(.sidebar.open:not(.right)) {
    padding-left: var(--pajakai-sidebar-w) !important;
    padding-right: 0 !important;
}
body .gradio-container .sidebar-parent > main.contain {
    flex: 1 1 auto !important;
    min-width: 0 !important;
    width: 100% !important;
    max-width: 1140px !important;
    margin: 0 auto !important;
    padding: 14px 24px 28px !important;
    box-sizing: border-box !important;
}
body .gradio-container .sidebar-parent:not(:has(.sidebar.open:not(.right))) > main.contain {
    padding-left: 44px !important;
}
body .gradio-container .sidebar-parent > main.contain > .column {
    min-width: 0 !important;
    width: 100% !important;
}
@media (max-width: 1120px) {
    :root {
        --pajakai-sidebar-w: 264px;
    }
    body .gradio-container .sidebar-parent > main.contain {
        padding: 12px 16px 24px !important;
    }
    body .gradio-container .sidebar-parent:not(:has(.sidebar.open:not(.right))) > main.contain {
        padding-left: 42px !important;
    }
}
@media (max-width: 719px) {
    :root {
        --pajakai-sidebar-w: min(296px, 84vw);
    }
    body .gradio-container .sidebar-parent,
    body .gradio-container .sidebar-parent:has(.sidebar.open:not(.right)) {
        padding-left: 0 !important;
        padding-right: 0 !important;
    }
    body .gradio-container .sidebar.open:not(.right) {
        box-shadow: 10px 0 32px rgba(15, 23, 42, 0.28) !important;
    }
    body .gradio-container .sidebar-parent > main.contain,
    body .gradio-container .sidebar-parent:not(:has(.sidebar.open:not(.right))) > main.contain {
        padding: 10px 12px 20px 38px !important;
    }
}
</style>
"""

CUSTOM_CSS = """
/* === Hero Bar Ramping === */
.pajakai-hero-row {
    align-items: center !important;
    gap: 12px !important;
    margin-bottom: 6px !important;
}
.pajakai-hero {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 4px 2px;
}
.pajakai-brand {
    display: flex;
    align-items: center;
    gap: 12px;
}
.pajakai-logo {
    width: 42px;
    height: 42px;
    border-radius: 12px;
    background: linear-gradient(135deg, #059669 0%, #0d9488 100%);
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    box-shadow: 0 4px 12px rgba(5, 150, 105, 0.28);
}
.pajakai-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.pajakai-title {
    font-size: 1.28rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--body-text-color);
    line-height: 1.2;
}
.pajakai-pill-live {
    font-size: 0.70rem;
    font-weight: 600;
    letter-spacing: 0.03em;
    text-transform: uppercase;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(16, 185, 129, 0.14);
    color: #059669;
    border: 1px solid rgba(16, 185, 129, 0.30);
}
.dark .pajakai-pill-live {
    color: #34d399;
}
.pajakai-subtitle {
    font-size: 0.84rem;
    color: var(--body-text-color-subdued);
    margin-top: 2px;
}
.pajakai-reg-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}
.pajakai-reg-pill {
    font-family: var(--font-mono);
    font-size: 0.72rem;
    font-weight: 600;
    padding: 4px 9px;
    border-radius: 8px;
    background: var(--background-fill-secondary);
    border: 1px solid var(--border-color-primary);
    color: var(--body-text-color-subdued);
}

/* === Strip Privasi & Disclaimer Halus === */
.pajakai-privacy-strip {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 8px 13px;
    margin-bottom: 10px;
    border-radius: 10px;
    font-size: 0.80rem;
    line-height: 1.45;
    background: rgba(245, 158, 11, 0.08);
    border: 1px solid rgba(217, 119, 6, 0.25);
    color: var(--body-text-color);
}
.pajakai-privacy-icon {
    flex-shrink: 0;
    line-height: 1.35;
}

/* === Navigasi Tab Utama === */
.pajakai-main-tabs > .tab-nav {
    border-bottom: 1px solid var(--border-color-primary) !important;
    gap: 6px !important;
    padding-bottom: 4px !important;
    margin-bottom: 12px !important;
}
.pajakai-main-tabs > .tab-nav > button {
    font-weight: 600 !important;
    font-size: 0.92rem !important;
    border-radius: 10px !important;
    padding: 8px 16px !important;
    border: 1px solid transparent !important;
    transition: all 0.16s ease !important;
}
.pajakai-main-tabs > .tab-nav > button.selected {
    background: rgba(16, 185, 129, 0.12) !important;
    border-color: rgba(16, 185, 129, 0.35) !important;
    color: #059669 !important;
}
.dark .pajakai-main-tabs > .tab-nav > button.selected {
    color: #34d399 !important;
}

/* === Kanvas Chat & Empty State === */
.pajakai-chatbot {
    border-radius: 16px !important;
    border: 1px solid var(--border-color-primary) !important;
    box-shadow: 0 2px 12px rgba(15, 23, 42, 0.04) !important;
}
.pajakai-chatbot .placeholder-content {
    height: auto !important;
    min-height: 100% !important;
    justify-content: center !important;
    padding: 14px 16px !important;
    box-sizing: border-box !important;
    overflow-x: hidden !important;
}
.pajakai-chatbot .placeholder {
    height: auto !important;
    flex-grow: 0 !important;
}
.pajakai-welcome {
    text-align: center;
    max-width: 640px;
    margin: 2px auto 6px;
    padding: 4px 8px;
}
.pajakai-welcome-icon {
    width: 44px;
    height: 44px;
    margin: 0 auto 8px;
    border-radius: 12px;
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid rgba(16, 185, 129, 0.25);
    color: #059669;
    display: flex;
    align-items: center;
    justify-content: center;
}
.dark .pajakai-welcome-icon {
    color: #34d399;
}
.pajakai-welcome-title {
    margin: 0 0 4px !important;
    font-size: 1.18rem !important;
    font-weight: 700 !important;
    letter-spacing: -0.02em;
    color: var(--body-text-color);
}
.pajakai-welcome-sub {
    margin: 0 0 10px !important;
    font-size: 0.85rem;
    color: var(--body-text-color-subdued);
    line-height: 1.48;
}
.pajakai-cap-row {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 6px;
    margin-bottom: 8px;
}
.pajakai-cap {
    font-size: 0.75rem;
    font-weight: 500;
    padding: 3px 9px;
    border-radius: 999px;
    background: var(--background-fill-secondary);
    border: 1px solid var(--border-color-primary);
    color: var(--body-text-color);
}
.pajakai-welcome-cue {
    font-size: 0.77rem;
    color: var(--body-text-color-subdued);
    margin-top: 2px;
}
.pajakai-chatbot .examples {
    display: grid !important;
    grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
    gap: 10px !important;
    width: 100% !important;
    max-width: 760px !important;
    margin: 6px auto 6px !important;
    padding: 4px 0 !important;
    box-sizing: border-box !important;
    overflow-x: hidden !important;
}
.pajakai-chatbot .example {
    border-radius: 12px !important;
    border: 1px solid var(--border-color-primary) !important;
    background: var(--background-fill-primary) !important;
    padding: 10px 12px !important;
    min-width: 0 !important;
    width: 100% !important;
    box-sizing: border-box !important;
    text-align: left !important;
    line-height: 1.42 !important;
    transition: border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease !important;
}
.pajakai-chatbot .example-text {
    white-space: normal !important;
    overflow-wrap: anywhere !important;
}
.pajakai-chatbot .example:hover {
    border-color: #10b981 !important;
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(16, 185, 129, 0.12) !important;
}

/* === Tipografi Editorial Markdown & Persamaan Matematika (KaTeX) === */
.pajakai-chatbot .prose,
.pajakai-chatbot .md {
    font-size: 0.94rem !important;
    line-height: 1.68 !important;
    color: var(--body-text-color) !important;
}
.pajakai-chatbot .prose h1,
.pajakai-chatbot .prose h2,
.pajakai-chatbot .prose h3,
.pajakai-chatbot .md h1,
.pajakai-chatbot .md h2,
.pajakai-chatbot .md h3 {
    font-weight: 700 !important;
    letter-spacing: -0.015em !important;
    margin: 0.95em 0 0.45em !important;
    color: var(--body-text-color) !important;
}
.pajakai-chatbot .prose h2,
.pajakai-chatbot .prose h3,
.pajakai-chatbot .md h2,
.pajakai-chatbot .md h3 {
    padding-bottom: 0.25em;
    border-bottom: 1px solid var(--border-color-primary);
}
.pajakai-chatbot .prose ul,
.pajakai-chatbot .prose ol,
.pajakai-chatbot .md ul,
.pajakai-chatbot .md ol {
    margin: 0.5em 0 0.75em !important;
    padding-left: 1.35em !important;
}
.pajakai-chatbot .prose li,
.pajakai-chatbot .md li {
    margin-bottom: 0.28em !important;
}
.pajakai-chatbot .prose table,
.pajakai-chatbot .md table {
    width: 100% !important;
    border-collapse: separate !important;
    border-spacing: 0 !important;
    margin: 0.85em 0 !important;
    border: 1px solid var(--border-color-primary) !important;
    border-radius: 10px !important;
    overflow: hidden !important;
    font-size: 0.86rem !important;
    font-variant-numeric: tabular-nums !important;
}
.pajakai-chatbot .prose th,
.pajakai-chatbot .md th {
    background: var(--background-fill-secondary) !important;
    font-weight: 700 !important;
    text-align: left !important;
    padding: 8px 12px !important;
    border-bottom: 1px solid var(--border-color-primary) !important;
}
.pajakai-chatbot .prose td,
.pajakai-chatbot .md td {
    padding: 8px 12px !important;
    border-bottom: 1px solid var(--border-color-primary) !important;
}
.pajakai-chatbot .prose tr:last-child td,
.pajakai-chatbot .md tr:last-child td {
    border-bottom: none !important;
}
.pajakai-chatbot .prose blockquote,
.pajakai-chatbot .md blockquote {
    margin: 0.8em 0 !important;
    padding: 10px 14px !important;
    border-left: 3px solid #10b981 !important;
    background: rgba(16, 185, 129, 0.07) !important;
    border-radius: 0 10px 10px 0 !important;
    color: var(--body-text-color) !important;
}
.pajakai-chatbot .prose code,
.pajakai-chatbot .md code {
    font-family: var(--font-mono) !important;
    font-size: 0.84em !important;
    padding: 2px 6px !important;
    border-radius: 6px !important;
    background: var(--background-fill-secondary) !important;
    border: 1px solid var(--border-color-primary) !important;
}
.pajakai-chatbot .prose pre,
.pajakai-chatbot .md pre {
    padding: 12px 14px !important;
    border-radius: 12px !important;
    background: var(--background-fill-secondary) !important;
    border: 1px solid var(--border-color-primary) !important;
    overflow-x: auto !important;
}
.pajakai-chatbot .prose pre code,
.pajakai-chatbot .md pre code {
    padding: 0 !important;
    border: none !important;
    background: transparent !important;
}
.pajakai-chatbot .katex-display {
    margin: 0.85em 0 !important;
    padding: 12px 16px !important;
    border-radius: 12px !important;
    background: var(--background-fill-secondary) !important;
    border: 1px solid var(--border-color-primary) !important;
    overflow-x: auto !important;
    overflow-y: hidden !important;
}
.pajakai-chatbot .katex {
    font-size: 1.03em !important;
}

/* === Kotak Rumus Matematis pada Kartu Slip Pajak === */
.pajakai-formula-box {
    margin: 12px 0 14px;
    padding: 10px 14px;
    border-radius: 10px;
    background: var(--background-fill-secondary);
    border: 1px solid var(--border-color-primary);
    border-left: 3px solid #10b981;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 0.80rem;
    line-height: 1.55;
    color: var(--body-text-color);
    overflow-x: auto;
}
.pajakai-formula-lbl {
    font-family: var(--font);
    font-size: 0.69rem;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--body-text-color-subdued);
    margin-bottom: 3px;
}

/* === Unified Pill Composer === */
.pajakai-composer textarea {
    border-radius: 14px !important;
    padding: 12px 14px !important;
    font-size: 0.94rem !important;
}
.pajakai-composer-hint {
    font-size: 0.76rem;
    color: var(--body-text-color-subdued);
    text-align: center;
    margin-top: 4px;
}

/* === Kalkulator Cepat: Input Panel, Presets & Readout === */
.pajakai-calc-card {
    background: var(--background-fill-primary);
    border: 1px solid var(--border-color-primary);
    border-radius: 16px;
    padding: 16px !important;
}
.pajakai-section-label {
    font-size: 0.75rem;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--body-text-color-subdued);
    margin-bottom: 4px;
}
.pajakai-preset-row {
    gap: 6px !important;
    flex-wrap: wrap !important;
    margin: 2px 0 6px !important;
}
.pajakai-preset-btn {
    min-width: 0 !important;
    flex: 1 1 auto !important;
    font-family: var(--font-mono) !important;
    font-size: 0.78rem !important;
    padding: 5px 8px !important;
    border-radius: 999px !important;
}
.pajakai-readout {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 9px 12px;
    border-radius: 10px;
    background: var(--background-fill-secondary);
    border: 1px dashed var(--border-color-primary);
    font-size: 0.80rem;
    color: var(--body-text-color-subdued);
}
.pajakai-readout strong {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    color: var(--body-text-color);
}

/* === Kartu Slip Pajak Fintech (Output Kanan) === */
.pajakai-slip {
    background: var(--background-fill-primary);
    border: 1px solid var(--border-color-primary);
    border-radius: 16px;
    padding: 20px;
    box-shadow: 0 4px 16px rgba(15, 23, 42, 0.05);
}
.pajakai-slip-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding-bottom: 14px;
    margin-bottom: 16px;
    border-bottom: 1px solid var(--border-color-primary);
}
.pajakai-slip-title {
    font-size: 0.96rem;
    font-weight: 700;
    color: var(--body-text-color);
}
.pajakai-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 0.74rem;
    font-weight: 700;
    letter-spacing: 0.02em;
    padding: 4px 10px;
    border-radius: 999px;
}
.pajakai-badge-emerald {
    background: rgba(16, 185, 129, 0.14);
    color: #047857;
    border: 1px solid rgba(16, 185, 129, 0.34);
}
.dark .pajakai-badge-emerald {
    color: #34d399;
}
.pajakai-badge-amber {
    background: rgba(245, 158, 11, 0.14);
    color: #b45309;
    border: 1px solid rgba(245, 158, 11, 0.34);
}
.dark .pajakai-badge-amber {
    color: #fbbf24;
}
.pajakai-badge-rose {
    background: rgba(244, 63, 94, 0.13);
    color: #be123c;
    border: 1px solid rgba(244, 63, 94, 0.32);
}
.dark .pajakai-badge-rose {
    color: #fb7185;
}
.pajakai-badge-sky {
    background: rgba(14, 165, 233, 0.14);
    color: #0369a1;
    border: 1px solid rgba(14, 165, 233, 0.32);
}
.dark .pajakai-badge-sky {
    color: #38bdf8;
}

.pajakai-kpi-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 16px;
}
.pajakai-kpi-grid.cols-3 {
    grid-template-columns: repeat(3, minmax(0, 1fr));
}
.pajakai-kpi {
    background: var(--background-fill-secondary);
    border: 1px solid var(--border-color-primary);
    border-radius: 12px;
    padding: 12px 14px;
}
.pajakai-kpi.highlight-emerald {
    background: rgba(16, 185, 129, 0.08);
    border-color: rgba(16, 185, 129, 0.32);
}
.pajakai-kpi.highlight-amber {
    background: rgba(245, 158, 11, 0.08);
    border-color: rgba(245, 158, 11, 0.30);
}
.pajakai-kpi.highlight-sky {
    background: rgba(14, 165, 233, 0.09);
    border-color: rgba(14, 165, 233, 0.32);
}
.pajakai-kpi-lbl {
    font-size: 0.70rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--body-text-color-subdued);
    margin-bottom: 4px;
}
.pajakai-kpi-val {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 1.24rem;
    font-weight: 700;
    color: var(--body-text-color);
    line-height: 1.2;
}
.pajakai-kpi-sub {
    font-size: 0.74rem;
    color: var(--body-text-color-subdued);
    margin-top: 3px;
}

/* === Batang Proporsi Visual === */
.pajakai-bar-wrap {
    margin-bottom: 16px;
}
.pajakai-bar-track {
    display: flex;
    height: 10px;
    width: 100%;
    border-radius: 999px;
    overflow: hidden;
    background: var(--background-fill-secondary);
    border: 1px solid var(--border-color-primary);
}
.pajakai-seg-thp { background: #10b981; }
.pajakai-seg-tax { background: #f59e0b; }
.pajakai-seg-dtp { background: #0ea5e9; }
.pajakai-bar-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 7px;
    font-size: 0.75rem;
    color: var(--body-text-color-subdued);
}
.pajakai-dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: 5px;
    vertical-align: middle;
}

/* === Tabel Rincian & Lapisan Pasal 17 === */
.pajakai-kv-table,
.pajakai-tier-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.83rem;
}
.pajakai-kv-table td {
    padding: 7px 2px;
    border-bottom: 1px solid var(--border-color-primary);
    color: var(--body-text-color);
}
.pajakai-kv-table tr:last-child td {
    border-bottom: none;
}
.pajakai-kv-table td:first-child {
    color: var(--body-text-color-subdued);
}
.pajakai-kv-table td:last-child {
    text-align: right;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-weight: 600;
}
.pajakai-tier-wrap {
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px solid var(--border-color-primary);
    overflow-x: auto;
}
.pajakai-tier-title {
    font-size: 0.76rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--body-text-color-subdued);
    margin-bottom: 8px;
}
.pajakai-tier-table th {
    text-align: left;
    font-size: 0.72rem;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--body-text-color-subdued);
    padding: 6px 8px;
    background: var(--background-fill-secondary);
    border-bottom: 1px solid var(--border-color-primary);
}
.pajakai-tier-table td {
    padding: 6px 8px;
    border-bottom: 1px solid var(--border-color-primary);
    color: var(--body-text-color);
}
.pajakai-tier-table th:nth-child(n+3),
.pajakai-tier-table td:nth-child(n+3) {
    text-align: right;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
}
.pajakai-slip-note {
    margin-top: 12px;
    padding: 9px 12px;
    border-radius: 10px;
    font-size: 0.79rem;
    line-height: 1.45;
    background: var(--background-fill-secondary);
    color: var(--body-text-color);
}
.pajakai-slip-foot {
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--border-color-primary);
    font-size: 0.74rem;
    color: var(--body-text-color-subdued);
}
.pajakai-error-card {
    padding: 16px 18px;
    border-radius: 14px;
    background: rgba(244, 63, 94, 0.08);
    border: 1px solid rgba(244, 63, 94, 0.30);
    color: var(--body-text-color);
    font-size: 0.88rem;
    line-height: 1.5;
}

/* === Sidebar Drawer & Daftar Riwayat Chat === */
.pajakai-sidebar-title {
    font-size: 0.96rem;
    font-weight: 700;
    margin-bottom: 2px;
    padding-right: 34px;
    color: var(--body-text-color);
}
.pajakai-sidebar-sub {
    font-size: 0.78rem;
    color: var(--body-text-color-subdued);
    margin-bottom: 10px;
}
.pajakai-history-heading {
    font-size: 0.74rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--body-text-color-subdued);
    margin: 10px 0 4px;
}
.pajakai-history-empty {
    font-size: 0.79rem;
    color: var(--body-text-color-subdued);
    padding: 10px 12px;
    border-radius: 10px;
    border: 1px dashed var(--border-color-primary);
    background: var(--background-fill-secondary);
    line-height: 1.45;
}
.pajakai-history-list .wrap {
    display: flex !important;
    flex-direction: column !important;
    gap: 6px !important;
    max-height: 300px;
    overflow-y: auto;
    padding-right: 2px;
}
.pajakai-history-list label {
    width: 100% !important;
    margin: 0 !important;
    padding: 8px 10px !important;
    border-radius: 10px !important;
    border: 1px solid var(--border-color-primary) !important;
    background: var(--background-fill-primary) !important;
    color: var(--body-text-color) !important;
    font-size: 0.80rem !important;
    line-height: 1.38 !important;
    cursor: pointer !important;
    transition: border-color 0.14s ease, background-color 0.14s ease !important;
}
.pajakai-history-list label:hover {
    border-color: #10b981 !important;
    background: rgba(16, 185, 129, 0.06) !important;
}
.pajakai-history-list label.selected {
    border-color: #10b981 !important;
    background: rgba(16, 185, 129, 0.14) !important;
    color: #065f46 !important;
    font-weight: 600 !important;
}
.pajakai-history-list label.selected span {
    color: inherit !important;
}
.pajakai-history-list input[type="radio"] {
    display: none !important;
}

@media (max-width: 900px) {
    .pajakai-chatbot .examples {
        grid-template-columns: 1fr !important;
    }
}

@media (max-width: 719px) {
    .pajakai-kpi-grid,
    .pajakai-kpi-grid.cols-3 {
        grid-template-columns: 1fr;
    }
    .pajakai-kpi-val {
        font-size: 1.12rem;
    }
}
"""


def build_pajakai_theme() -> gr.themes.Base:
    """Bangun tema Gradio 6.32 khusus PajakAI Copilot (Emerald Fintech + Slate, Light/Dark)."""
    return gr.themes.Soft(
        primary_hue=gr.themes.colors.emerald,
        secondary_hue=gr.themes.colors.teal,
        neutral_hue=gr.themes.colors.slate,
        spacing_size=gr.themes.sizes.spacing_md,
        radius_size=gr.themes.sizes.radius_lg,
        text_size=gr.themes.sizes.text_md,
        font=(
            gr.themes.GoogleFont("Plus Jakarta Sans"),
            "ui-sans-serif",
            "system-ui",
            "sans-serif",
        ),
        font_mono=(
            gr.themes.GoogleFont("JetBrains Mono"),
            "ui-monospace",
            "Consolas",
            "monospace",
        ),
    ).set(
        body_background_fill="#f8fafc",
        body_background_fill_dark="#0b1120",
        background_fill_primary="#ffffff",
        background_fill_primary_dark="#111827",
        background_fill_secondary="#f1f5f9",
        background_fill_secondary_dark="#1e293b",
        block_background_fill="#ffffff",
        block_background_fill_dark="#111827",
        block_border_color="#e2e8f0",
        block_border_color_dark="#1f2937",
        block_radius="14px",
        block_shadow="0 1px 3px rgba(15, 23, 42, 0.05)",
        block_shadow_dark="0 1px 4px rgba(0, 0, 0, 0.35)",
        input_radius="12px",
        input_border_color="#cbd5e1",
        input_border_color_dark="#334155",
        input_border_color_focus="#10b981",
        input_border_color_focus_dark="#34d399",
        button_large_radius="12px",
        button_small_radius="10px",
        button_primary_background_fill="#059669",
        button_primary_background_fill_hover="#047857",
        button_primary_background_fill_dark="#10b981",
        button_primary_background_fill_hover_dark="#059669",
        button_primary_text_color="#ffffff",
        button_primary_text_color_dark="#022c22",
    )


_CODE_SPLIT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")
_DISPLAY_DOLLAR_RE = re.compile(r"\$\$([\s\S]+?)\$\$")
_DISPLAY_BRACKET_RE = re.compile(r"\\\[([\s\S]+?)\\\]")
_INLINE_PAREN_RE = re.compile(r"\\\(([\s\S]+?)\\\)")
_INLINE_LATEX_DOLLAR_RE = re.compile(
    r"(?<!\\)\$(?!\$)([^$\n]*\\[a-zA-Z]+[^$\n]*)(?<!\\)\$(?!\$)(?!\d)"
)
_CURRENCY_PROSE_TOKEN_RE = re.compile(r"(?<!\\)\$\d[\d.,]*(?=\s+[A-Za-z(])")
_INLINE_DOLLAR_RE = re.compile(r"(?<!\\)\$(?!\$)([^\n$]+?)(?<!\\)\$(?!\$)(?!\d)")
_LEGACY_ESCAPED_OP_RE = re.compile(r"\\\$\s*([-+=*/<>]|\\[a-zA-Z]+)\s*\\\$")
_MATH_TOKEN_RE = re.compile(r"(\\[a-zA-Z]+|[=^_+*/<>×÷≤≥±%-])")
_CURRENCY_PROSE_RE = re.compile(r"^\d[\d.,]*\s+[A-Za-z]{2,}")
_DANGLING_OP_RE = re.compile(r"[-+*/=<>]$")
_TRIVIAL_INLINE_MATH_MAP: dict[str, str] = {
    "-": "-",
    "+": "+",
    "=": "=",
    "*": "×",
    "/": "/",
    "<": "<",
    ">": ">",
    r"\-": "-",
    r"\times": "×",
    r"\cdot": "·",
    r"\div": "÷",
    r"\pm": "±",
    r"\to": "→",
    r"\rightarrow": "→",
    r"\Rightarrow": "⇒",
    r"\leftarrow": "←",
    r"\le": "≤",
    r"\leq": "≤",
    r"\ge": "≥",
    r"\geq": "≥",
    r"\neq": "≠",
    r"\ne": "≠",
    r"\approx": "≈",
}


def _collapse_math_newlines(expr: str) -> str:
    """Rapatkan baris kosong/newline dalam ekspresi LaTeX agar aman terhadap line_breaks=True."""
    return " ".join(part.strip() for part in expr.splitlines() if part.strip())


def _normalize_prose_math(segment: str) -> str:
    """Rapikan blok LaTeX & cegah simbol dolar merusak render Markdown/KaTeX pada teks non-kode."""
    placeholders: dict[str, str] = {}

    def _stash(rendered: str) -> str:
        token = f"@@MATH{len(placeholders)}@@"
        placeholders[token] = rendered
        return token

    def _render_inline_math(inner: str) -> str:
        cleaned = _collapse_math_newlines(inner)
        if cleaned in _TRIVIAL_INLINE_MATH_MAP:
            return _TRIVIAL_INLINE_MATH_MAP[cleaned]
        return _stash(rf"\({cleaned}\)")

    # 1. Amankan blok display math $$...$$ dan \[...\] dengan jarak baris bersih
    segment = _DISPLAY_DOLLAR_RE.sub(
        lambda m: _stash(f"\n\n$${_collapse_math_newlines(m.group(1))}$$\n\n"),
        segment,
    )
    segment = _DISPLAY_BRACKET_RE.sub(
        lambda m: _stash(f"\n\n$${_collapse_math_newlines(m.group(1))}$$\n\n"),
        segment,
    )

    # 2. Amankan inline math \(...\) dari line break & sederhanakan operator tunggal
    segment = _INLINE_PAREN_RE.sub(lambda m: _render_inline_math(m.group(1)), segment)

    # 3. Pulihkan artefak legacy \$-\$ / \$\to\$ (bila ada di riwayat tersimpan lama)
    segment = _LEGACY_ESCAPED_OP_RE.sub(
        lambda m: _TRIVIAL_INLINE_MATH_MAP.get(m.group(1).strip(), m.group(0)),
        segment,
    )

    # 4. Prioritaskan inline math $...$ yang memuat perintah LaTeX (mis. \times, \le, \text)
    #    dan konversi ke \(...\) (atau Unicode polos untuk simbol tunggal seperti \to, \times)
    segment = _INLINE_LATEX_DOLLAR_RE.sub(lambda m: _render_inline_math(m.group(1)), segment)

    # 5. Lindungi nominal mata uang dolar yang diikuti kata prosa (mis. "$1,500 dengan ...")
    #    agar tidak memakan delimiter pembuka rumus $...$ berikutnya di baris yang sama
    segment = _CURRENCY_PROSE_TOKEN_RE.sub(lambda m: _stash(m.group(0)), segment)

    # 6. Konversi sisa $...$ matematika sederhana (termasuk '-') ke \(...\) atau Unicode polos;
    #    biarkan nominal mata uang dolar tetap polos (aman karena '$' bukan delimiter frontend)
    def _classify_inline_dollar(match: re.Match[str]) -> str:
        """Bedakan inline math sederhana vs nominal mata uang dolar dan konversi ke \\(...\\)."""
        inner = match.group(1).strip()
        if not inner:
            return match.group(0)
        if inner in _TRIVIAL_INLINE_MATH_MAP:
            return _TRIVIAL_INLINE_MATH_MAP[inner]
        looks_like_currency_prose = bool(_CURRENCY_PROSE_RE.match(inner))
        has_dangling_op = len(inner) > 1 and bool(_DANGLING_OP_RE.search(inner))
        if (
            _MATH_TOKEN_RE.search(inner)
            and not looks_like_currency_prose
            and not has_dangling_op
        ):
            return _stash(rf"\({inner}\)")
        return match.group(0)

    segment = _INLINE_DOLLAR_RE.sub(_classify_inline_dollar, segment)

    for token, rendered in placeholders.items():
        segment = segment.replace(token, rendered)
    return re.sub(r"\n{3,}", "\n\n", segment)


def format_markdown_for_ui(text: str) -> str:
    """Format teks Markdown & ekspresi matematika LaTeX agar ter-render rapi di gr.Chatbot."""
    if not text:
        return ""
    parts = _CODE_SPLIT_RE.split(text)
    formatted: list[str] = []
    for idx, part in enumerate(parts):
        # Indeks ganjil adalah blok kode (```...``` atau `...`) -> pertahankan apa adanya
        formatted.append(part if idx % 2 == 1 else _normalize_prose_math(part))
    return "".join(formatted).strip()


def format_idr(val: int | float) -> str:
    """Format nominal Rupiah dengan pemisah ribuan titik khas Indonesia."""
    sign = "-" if val < 0 else ""
    return f"{sign}Rp {abs(round(val)):,}".replace(",", ".")


def format_node_label(node_name: str) -> str:
    """Ubah nama node internal LangGraph menjadi label bahasa Indonesia ramah pengguna."""
    icon, label = NODE_DISPLAY_META.get(node_name, ("⚙️", node_name))
    return f"{icon} **{label}** (`{node_name}`)"


def render_validation_error_html(message: str) -> str:
    """Render kartu peringatan input belum valid yang aman terhadap XSS."""
    safe_msg = html.escape(str(message or "Input tidak valid."))
    return (
        "<div class='pajakai-error-card'>"
        "<strong>⚠️ Input Belum Valid</strong><br/>"
        f"{safe_msg}"
        "</div>"
    )


def render_ter_slip_html(res: dict[str, Any]) -> str:
    """Render Kartu Slip Pajak TER Bulanan (PP 58/2023) dengan KPI & batang proporsi."""
    bruto = int(res["total_bruto_bulanan"])
    gaji = int(res["gaji_bruto_bulanan"])
    thr = int(res["tunjangan_atau_thr"])
    pph = int(res["pph21_bulanan"])
    thp = int(res["take_home_pay_estimasi"])
    tarif = float(res["tarif_ter_persen"])
    ptkp = html.escape(str(res["status_ptkp"]))
    kat = html.escape(str(res["kategori_ter"]))
    dasar = html.escape(str(res["dasar_hukum"]))

    tax_pct = min(100.0, (pph / bruto * 100.0)) if bruto > 0 else 0.0
    thp_pct = max(0.0, 100.0 - tax_pct) if bruto > 0 else 100.0
    badge_cls = "pajakai-badge-emerald" if pph == 0 else "pajakai-badge-amber"

    return (
        "<div class='pajakai-slip'>"
        "<div class='pajakai-slip-head'>"
        "<span class='pajakai-slip-title'>Slip Simulasi PPh 21 Bulanan (TER)</span>"
        f"<span class='pajakai-badge {badge_cls}'>TER Kategori {kat} · {tarif:.2f}%</span>"
        "</div>"
        "<div class='pajakai-kpi-grid'>"
        "<div class='pajakai-kpi highlight-amber'>"
        "<div class='pajakai-kpi-lbl'>Potongan PPh 21 Bulan Ini</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph)}</div>"
        f"<div class='pajakai-kpi-sub'>Tarif Efektif {tarif:.2f}% × Bruto</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-emerald'>"
        "<div class='pajakai-kpi-lbl'>Estimasi Take-Home Pay</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(thp)}</div>"
        f"<div class='pajakai-kpi-sub'>{thp_pct:.2f}% dari penghasilan bruto</div>"
        "</div>"
        "</div>"
        "<div class='pajakai-bar-wrap'>"
        "<div class='pajakai-bar-track'>"
        f"<div class='pajakai-seg-thp' style='width:{thp_pct:.2f}%'></div>"
        f"<div class='pajakai-seg-tax' style='width:{tax_pct:.2f}%'></div>"
        "</div>"
        "<div class='pajakai-bar-legend'>"
        f"<span><i class='pajakai-dot pajakai-seg-thp'></i>Take-Home Pay ({thp_pct:.2f}%)</span>"
        f"<span><i class='pajakai-dot pajakai-seg-tax'></i>PPh 21 Dipotong ({tax_pct:.2f}%)</span>"
        "</div>"
        "</div>"
        "<div class='pajakai-formula-box'>"
        "<div class='pajakai-formula-lbl'>Rumus Deterministik (PP 58/2023)</div>"
        f"PPh 21 = Bruto × Tarif TER = {format_idr(bruto)} × {tarif:.2f}% "
        f"= <strong>{format_idr(pph)}</strong>"
        "</div>"
        "<table class='pajakai-kv-table'>"
        f"<tr><td>Gaji Bruto Teratur</td><td>{format_idr(gaji)}</td></tr>"
        f"<tr><td>THR / Bonus Bulan Berjalan</td><td>{format_idr(thr)}</td></tr>"
        f"<tr><td>Total Penghasilan Bruto</td><td>{format_idr(bruto)}</td></tr>"
        f"<tr><td>Status PTKP / Kategori TER</td><td>{ptkp} · Kategori {kat}</td></tr>"
        "</table>"
        f"<div class='pajakai-slip-foot'>Dasar Hukum: {dasar}</div>"
        "</div>"
    )


def render_dtp_slip_html(res: dict[str, Any]) -> str:
    """Render Kartu Verifikasi Insentif PPh 21 DTP 2026 (PMK 105/2025) 3 segmen."""
    eligible = bool(res["is_eligible_dtp"])
    bruto_tetap = int(res["bruto_tetap_teratur"])
    thr = int(res["penghasilan_tidak_teratur"])
    total_bruto = bruto_tetap + thr
    dtp_amt = int(res["pph21_ditanggung_pemerintah"])
    dipotong = int(res["pph21_dipotong_pegawai"])
    thp_bersih = int(res["take_home_pay_bersih"])
    klu = html.escape(str(res["kode_klu"]))
    sektor = html.escape(
        str(res.get("nama_sektor") or "Tidak terdaftar di Lampiran A PMK 105/2025")
    )
    deskripsi = html.escape(str(res.get("deskripsi_klu") or "-"))
    alasan = html.escape(str(res["alasan"]))
    dasar = html.escape(str(res["dasar_hukum"]))

    badge_cls = "pajakai-badge-emerald" if eligible else "pajakai-badge-rose"
    badge_txt = "✅ LAYAK DTP 2026" if eligible else "❌ TIDAK LAYAK DTP 2026"

    if total_bruto > 0:
        dtp_pct = min(100.0, dtp_amt / total_bruto * 100.0)
        tax_pct = min(100.0 - dtp_pct, dipotong / total_bruto * 100.0)
        base_thp_pct = max(0.0, 100.0 - dtp_pct - tax_pct)
    else:
        dtp_pct, tax_pct, base_thp_pct = 0.0, 0.0, 100.0

    return (
        "<div class='pajakai-slip'>"
        "<div class='pajakai-slip-head'>"
        "<span class='pajakai-slip-title'>Hasil Verifikasi Insentif DTP 2026</span>"
        f"<span class='pajakai-badge {badge_cls}'>{badge_txt}</span>"
        "</div>"
        "<div class='pajakai-kpi-grid cols-3'>"
        "<div class='pajakai-kpi highlight-sky'>"
        "<div class='pajakai-kpi-lbl'>DTP Pemerintah (Tunai)</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(dtp_amt)}</div>"
        "<div class='pajakai-kpi-sub'>Dibayarkan tunai ke pegawai</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-amber'>"
        "<div class='pajakai-kpi-lbl'>Dipotong Pegawai</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(dipotong)}</div>"
        "<div class='pajakai-kpi-sub'>Beban potongan PPh 21</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-emerald'>"
        "<div class='pajakai-kpi-lbl'>Take-Home Pay Bersih</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(thp_bersih)}</div>"
        "<div class='pajakai-kpi-sub'>Diterima penuh bulan ini</div>"
        "</div>"
        "</div>"
        "<div class='pajakai-bar-wrap'>"
        "<div class='pajakai-bar-track'>"
        f"<div class='pajakai-seg-thp' style='width:{base_thp_pct:.2f}%'></div>"
        f"<div class='pajakai-seg-dtp' style='width:{dtp_pct:.2f}%'></div>"
        f"<div class='pajakai-seg-tax' style='width:{tax_pct:.2f}%'></div>"
        "</div>"
        "<div class='pajakai-bar-legend'>"
        f"<span><i class='pajakai-dot pajakai-seg-thp'></i>THP Dasar ({base_thp_pct:.2f}%)</span>"
        f"<span><i class='pajakai-dot pajakai-seg-dtp'></i>"
        f"Tambahan Tunai DTP ({dtp_pct:.2f}%)</span>"
        f"<span><i class='pajakai-dot pajakai-seg-tax'></i>Dipotong ({tax_pct:.2f}%)</span>"
        "</div>"
        "</div>"
        f"<div class='pajakai-slip-note'><strong>Alasan Verifikasi:</strong> {alasan}</div>"
        "<div class='pajakai-formula-box'>"
        "<div class='pajakai-formula-lbl'>Formula Take-Home Pay (PMK 105/2025)</div>"
        + (
            f"THP Bersih = {format_idr(total_bruto)} (PPh 21 {format_idr(dtp_amt)} "
            f"dibayar tunai pemerintah) = <strong>{format_idr(thp_bersih)}</strong>"
            if eligible
            else f"THP Bersih = {format_idr(total_bruto)} − {format_idr(dipotong)} "
            f"= <strong>{format_idr(thp_bersih)}</strong>"
        )
        + "</div>"
        "<table class='pajakai-kv-table' style='margin-top:10px;'>"
        f"<tr><td>Kode KLU Pemberi Kerja</td><td>{klu}</td></tr>"
        f"<tr><td>Sektor Industri</td><td>{sektor}</td></tr>"
        f"<tr><td>Deskripsi KLU</td><td>{deskripsi}</td></tr>"
        f"<tr><td>Batas Bruto Tetap PMK 105/2025</td><td>≤ Rp 10.000.000/bln</td></tr>"
        "</table>"
        f"<div class='pajakai-slip-foot'>Dasar Hukum: {dasar}</div>"
        "</div>"
    )


def render_december_slip_html(res: dict[str, Any]) -> str:
    """Render Kartu Slip Rekonsiliasi Desember + Tabel Lapisan Progresif Pasal 17 UU HPP."""
    status_raw = str(res["status_rekonsiliasi"])
    status_label = html.escape(status_raw.upper().replace("_", " "))
    pph_dec = int(res["pph21_desember"])
    pph_year = int(res["pph21_terutang_tahunan"])
    jan_nov = int(res["total_pph21_dipotong_jan_nov"])
    bruto = int(res["bruto_tahunan"])
    biaya_jab = int(res["biaya_jabatan"])
    iuran_pensiun = int(res.get("iuran_pensiun_tahunan", 0))
    zakat = int(res.get("zakat_tahunan", 0))
    neto = int(res["penghasilan_neto_tahunan"])
    pkp = int(res["pkp_tahunan"])
    ptkp_val = int(res["nilai_ptkp_tahunan"])
    bulan = int(res["jumlah_bulan_bekerja"])
    dasar = html.escape(str(res["dasar_hukum"]))

    if status_raw == "lebih_bayar":
        badge_cls = "pajakai-badge-sky"
        kpi_cls = "highlight-sky"
        sub_txt = "Dikembalikan pemberi kerja ke pegawai"
    elif status_raw == "nihil":
        badge_cls = "pajakai-badge-emerald"
        kpi_cls = "highlight-emerald"
        sub_txt = "Tidak ada tambahan potongan Desember"
    else:
        badge_cls = "pajakai-badge-amber"
        kpi_cls = "highlight-amber"
        sub_txt = "Sisa potongan pada slip gaji Desember"

    tier_rows_html = ""
    for layer in res.get("breakdown_lapisan") or []:
        lapisan = int(layer["lapisan"])
        tarif = float(layer["tarif_persen"])
        pkp_kena = int(layer["pkp_terkena"])
        pph_lap = int(layer["pph21_lapisan"])
        tier_rows_html += (
            f"<tr>"
            f"<td>Lapisan {lapisan}</td>"
            f"<td>{tarif:.0f}%</td>"
            f"<td>{format_idr(pkp_kena)}</td>"
            f"<td><strong>{format_idr(pph_lap)}</strong></td>"
            f"</tr>"
        )

    tier_block = ""
    if tier_rows_html:
        tier_block = (
            "<div class='pajakai-tier-wrap'>"
            "<div class='pajakai-tier-title'>Rincian Tarif Progresif Pasal 17 UU HPP</div>"
            "<table class='pajakai-tier-table'>"
            "<thead><tr><th>Lapisan</th><th>Tarif</th><th>PKP Terkena</th>"
            "<th>PPh 21</th></tr></thead>"
            f"<tbody>{tier_rows_html}</tbody>"
            "</table>"
            "</div>"
        )

    extra_deductions = ""
    if iuran_pensiun > 0:
        extra_deductions += (
            f"<tr><td>Iuran Pensiun / THT Setahun</td><td>-{format_idr(iuran_pensiun)}</td></tr>"
        )
    if zakat > 0:
        extra_deductions += f"<tr><td>Zakat Wajib Setahun</td><td>-{format_idr(zakat)}</td></tr>"

    return (
        "<div class='pajakai-slip'>"
        "<div class='pajakai-slip-head'>"
        "<span class='pajakai-slip-title'>Slip Rekonsiliasi Masa Pajak Desember</span>"
        f"<span class='pajakai-badge {badge_cls}'>{status_label}</span>"
        "</div>"
        "<div class='pajakai-kpi-grid'>"
        f"<div class='pajakai-kpi {kpi_cls}'>"
        "<div class='pajakai-kpi-lbl'>PPh 21 Bulan Desember</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph_dec)}</div>"
        f"<div class='pajakai-kpi-sub'>{sub_txt}</div>"
        "</div>"
        "<div class='pajakai-kpi'>"
        "<div class='pajakai-kpi-lbl'>Total PPh 21 Setahun (Pasal 17)</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph_year)}</div>"
        f"<div class='pajakai-kpi-sub'>Sudah dipotong Jan–Nov: {format_idr(jan_nov)}</div>"
        "</div>"
        "</div>"
        "<div class='pajakai-formula-box'>"
        "<div class='pajakai-formula-lbl'>Formula Rekonsiliasi (PMK 168/2023)</div>"
        f"PKP = ⌊({format_idr(neto)} − {format_idr(ptkp_val)}) / 1.000⌋ × 1.000 "
        f"= <strong>{format_idr(pkp)}</strong><br/>"
        f"PPh Desember = {format_idr(pph_year)} − {format_idr(jan_nov)} "
        f"= <strong>{format_idr(pph_dec)}</strong>"
        "</div>"
        "<table class='pajakai-kv-table'>"
        f"<tr><td>Penghasilan Bruto Setahun</td><td>{format_idr(bruto)}</td></tr>"
        f"<tr><td>Biaya Jabatan ({bulan} bln, 5% maks 500rb/bln)</td>"
        f"<td>-{format_idr(biaya_jab)}</td></tr>"
        f"{extra_deductions}"
        f"<tr><td>Penghasilan Neto Setahun</td><td>{format_idr(neto)}</td></tr>"
        f"<tr><td>PTKP Tahunan</td><td>-{format_idr(ptkp_val)}</td></tr>"
        f"<tr><td>PKP Setahun (dibulatkan ribuan penuh)</td><td>{format_idr(pkp)}</td></tr>"
        "</table>"
        f"{tier_block}"
        f"<div class='pajakai-slip-foot'>Dasar Hukum: {dasar}</div>"
        "</div>"
    )


def render_ter_daily_slip_html(res: dict[str, Any]) -> str:
    """Render Kartu Slip PPh 21 Pegawai Tidak Tetap / Pekerja Lepas (TER Harian / Pasal 17)."""
    total_bruto = int(res["total_bruto"])
    hari = int(res["jumlah_hari_kerja"])
    avg_daily = int(res["rata_rata_bruto_harian"])
    pph_daily = int(res["pph21_per_hari"])
    pph_total = int(res["pph21_total"])
    thp_total = int(res["take_home_pay_total"])
    skema = str(res["skema_tarif"])
    tarif_ter = res.get("tarif_ter_harian_persen")
    dpp_daily = res.get("dpp_harian")
    catatan = html.escape(str(res.get("catatan_kepatuhan") or ""))
    dasar = html.escape(str(res["dasar_hukum"]))

    tax_pct = min(100.0, (pph_total / total_bruto * 100.0)) if total_bruto > 0 else 0.0
    thp_pct = max(0.0, 100.0 - tax_pct) if total_bruto > 0 else 100.0

    if skema == "ter_harian_0":
        badge_cls = "pajakai-badge-emerald"
        badge_txt = "TER Harian · 0,00%"
        formula_html = (
            f"Rata-rata harian {format_idr(avg_daily)} ≤ Rp 450.000 → "
            f"PPh 21 = 0% × {format_idr(avg_daily)} = <strong>Rp 0</strong>"
        )
    elif skema == "ter_harian_0_5":
        badge_cls = "pajakai-badge-amber"
        badge_txt = f"TER Harian · {float(tarif_ter or 0.5):.2f}%"
        formula_html = (
            f"PPh 21/hari = 0,5% × {format_idr(avg_daily)} = "
            f"<strong>{format_idr(pph_daily)}</strong>"
            + (
                f"<br/>Total ({hari} hari) = {format_idr(pph_daily)} × {hari} = "
                f"<strong>{format_idr(pph_total)}</strong>"
                if hari > 1
                else ""
            )
        )
    else:
        badge_cls = "pajakai-badge-amber"
        badge_txt = "Pasal 17 × 50% (> Rp 2,5 Jt/hr)"
        formula_html = (
            f"DPP Harian = 50% × {format_idr(avg_daily)} = {format_idr(int(dpp_daily or 0))}<br/>"
            f"PPh 21/hari (Pasal 17) = <strong>{format_idr(pph_daily)}</strong>"
            + (
                f" × {hari} hari = <strong>{format_idr(pph_total)}</strong>"
                if hari > 1
                else ""
            )
        )

    tier_rows_html = ""
    for layer in res.get("breakdown_lapisan") or []:
        tier_rows_html += (
            f"<tr><td>Lapisan {int(layer['lapisan'])}</td>"
            f"<td>{float(layer['tarif_persen']):.0f}%</td>"
            f"<td>{format_idr(int(layer['pkp_terkena']))}</td>"
            f"<td><strong>{format_idr(int(layer['pph21_lapisan']))}</strong></td></tr>"
        )
    tier_block = (
        "<div class='pajakai-tier-wrap'>"
        "<div class='pajakai-tier-title'>Rincian Lapisan Pasal 17 (Per Hari)</div>"
        "<table class='pajakai-tier-table'>"
        "<thead><tr><th>Lapisan</th><th>Tarif</th><th>DPP Terkena</th><th>PPh 21</th></tr></thead>"
        f"<tbody>{tier_rows_html}</tbody></table></div>"
        if tier_rows_html
        else ""
    )

    cal = res.get("periode_kalender") if isinstance(res.get("periode_kalender"), dict) else None
    cal_row = ""
    cal_note_block = ""
    if cal:
        cal_label = html.escape(
            f"{cal.get('nama_bulan', '')} {cal.get('tahun', '')} "
            f"({cal.get('hari_kerja_per_minggu', 5)} hr/mgg)"
        )
        cal_row = f"<tr><td>Periode Kalender (Python)</td><td>{cal_label}</td></tr>"
        cal_note_txt = html.escape(str(cal.get("catatan_kalender") or ""))
        if cal_note_txt:
            cal_note_block = (
                f"<div class='pajakai-slip-note'><strong>📅 Rincian Kalender:</strong> "
                f"{cal_note_txt}</div>"
            )

    return (
        "<div class='pajakai-slip'>"
        "<div class='pajakai-slip-head'>"
        "<span class='pajakai-slip-title'>Slip PPh 21 Pegawai Tidak Tetap (Pekerja Lepas)</span>"
        f"<span class='pajakai-badge {badge_cls}'>{badge_txt}</span>"
        "</div>"
        "<div class='pajakai-kpi-grid cols-3'>"
        "<div class='pajakai-kpi highlight-amber'>"
        "<div class='pajakai-kpi-lbl'>PPh 21 Per Hari</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph_daily)}</div>"
        f"<div class='pajakai-kpi-sub'>Atas bruto {format_idr(avg_daily)}/hr</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-sky'>"
        f"<div class='pajakai-kpi-lbl'>Total PPh 21 ({hari} Hr)</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph_total)}</div>"
        f"<div class='pajakai-kpi-sub'>Tarif efektif {tax_pct:.2f}% (tanpa PTKP)</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-emerald'>"
        "<div class='pajakai-kpi-lbl'>Estimasi Take-Home Pay</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(thp_total)}</div>"
        f"<div class='pajakai-kpi-sub'>{thp_pct:.2f}% dari total upah</div>"
        "</div>"
        "</div>"
        "<div class='pajakai-bar-wrap'>"
        "<div class='pajakai-bar-track'>"
        f"<div class='pajakai-seg-thp' style='width:{thp_pct:.2f}%'></div>"
        f"<div class='pajakai-seg-tax' style='width:{tax_pct:.2f}%'></div>"
        "</div>"
        "<div class='pajakai-bar-legend'>"
        f"<span><i class='pajakai-dot pajakai-seg-thp'></i>Take-Home Pay ({thp_pct:.2f}%)</span>"
        f"<span><i class='pajakai-dot pajakai-seg-tax'></i>PPh 21 Dipotong ({tax_pct:.2f}%)</span>"
        "</div>"
        "</div>"
        "<div class='pajakai-formula-box'>"
        "<div class='pajakai-formula-lbl'>Rumus Deterministik (PP 58/2023 &amp; PMK 168/2023)</div>"
        f"{formula_html}"
        "</div>"
        "<table class='pajakai-kv-table'>"
        f"{cal_row}"
        f"<tr><td>Total Penghasilan Bruto</td><td>{format_idr(total_bruto)}</td></tr>"
        f"<tr><td>Jumlah Hari Kerja</td><td>{hari} hari</td></tr>"
        f"<tr><td>Rata-Rata Bruto Harian</td><td>{format_idr(avg_daily)}/hari</td></tr>"
        "<tr><td>Status PTKP</td><td>Tidak diperlukan (TER Harian / Pasal 17)</td></tr>"
        "</table>"
        f"{tier_block}"
        f"{cal_note_block}"
        f"<div class='pajakai-slip-note'><strong>Catatan Kepatuhan:</strong> {catatan}</div>"
        f"<div class='pajakai-slip-foot'>Dasar Hukum: {dasar}</div>"
        "</div>"
    )


def render_bukan_pegawai_slip_html(res: dict[str, Any]) -> str:
    """Render Kartu Slip PPh 21 Bukan Pegawai / Freelancer / Tenaga Ahli (PMK 168/2023)."""
    bruto = int(res["penghasilan_bruto"])
    tarif_harian = res.get("tarif_per_hari")
    hari_kerja = res.get("jumlah_hari_kerja")
    cal = res.get("periode_kalender") if isinstance(res.get("periode_kalender"), dict) else None
    biaya = int(res.get("biaya_pengurang_jasa", 0))
    is_katering = bool(res.get("is_jasa_katering", False))
    bruto_dasar = int(res["bruto_dasar"])
    dpp = int(res["dpp_50_persen"])
    pph = int(res["pph21_terutang"])
    thp = int(res["take_home_pay_estimasi"])
    eff_pct = float(res["tarif_efektif_persen"])
    catatan_subjek = html.escape(str(res.get("catatan_klasifikasi_subjek") or ""))
    catatan = html.escape(str(res.get("catatan_kepatuhan") or ""))
    dasar = html.escape(str(res["dasar_hukum"]))

    tax_pct = min(100.0, (pph / bruto * 100.0)) if bruto > 0 else 0.0
    thp_pct = max(0.0, 100.0 - tax_pct) if bruto > 0 else 100.0

    tier_rows_html = ""
    for layer in res.get("breakdown_lapisan") or []:
        tier_rows_html += (
            f"<tr><td>Lapisan {int(layer['lapisan'])}</td>"
            f"<td>{float(layer['tarif_persen']):.0f}%</td>"
            f"<td>{format_idr(int(layer['pkp_terkena']))}</td>"
            f"<td><strong>{format_idr(int(layer['pph21_lapisan']))}</strong></td></tr>"
        )
    tier_block = (
        "<div class='pajakai-tier-wrap'>"
        "<div class='pajakai-tier-title'>Rincian Tarif Progresif Pasal 17 atas DPP 50%</div>"
        "<table class='pajakai-tier-table'>"
        "<thead><tr><th>Lapisan</th><th>Tarif</th><th>DPP Terkena</th><th>PPh 21</th></tr></thead>"
        f"<tbody>{tier_rows_html}</tbody></table></div>"
        if tier_rows_html
        else ""
    )

    cal_rows = ""
    cal_note_block = ""
    if cal:
        cal_label = html.escape(
            f"{cal.get('nama_bulan', '')} {cal.get('tahun', '')} "
            f"({cal.get('hari_kerja_efektif', hari_kerja)} hr · "
            f"{cal.get('hari_kerja_per_minggu', 5)} hr/mgg)"
        )
        cal_rows += f"<tr><td>Periode Kalender (Python)</td><td>{cal_label}</td></tr>"
        cal_note_txt = html.escape(str(cal.get("catatan_kalender") or ""))
        if cal_note_txt:
            cal_note_block = (
                f"<div class='pajakai-slip-note'><strong>📅 Rincian Kalender:</strong> "
                f"{cal_note_txt}</div>"
            )
    if tarif_harian is not None and hari_kerja is not None:
        cal_rows += (
            f"<tr><td>Basis Harian</td>"
            f"<td>{format_idr(int(tarif_harian))}/hari × {int(hari_kerja)} hari</td></tr>"
        )

    subjek_note_block = (
        f"<div class='pajakai-slip-note'><strong>⚖️ Catatan Klasifikasi Subjek:</strong> "
        f"{catatan_subjek}</div>"
        if catatan_subjek
        else ""
    )

    deduction_row = (
        f"<tr><td>Pengurang Biaya Tenaga Kerja / Material</td><td>-{format_idr(biaya)}</td></tr>"
        if biaya > 0
        else (
            "<tr><td>Jenis Jasa</td><td>Jasa Katering (Bruto Penuh Tanpa Pengurang)</td></tr>"
            if is_katering
            else ""
        )
    )

    return (
        "<div class='pajakai-slip'>"
        "<div class='pajakai-slip-head'>"
        "<span class='pajakai-slip-title'>Slip PPh 21 Bukan Pegawai / Freelancer</span>"
        f"<span class='pajakai-badge pajakai-badge-amber'>"
        f"50% × Pasal 17 · Efektif {eff_pct:.2f}%</span>"
        "</div>"
        "<div class='pajakai-kpi-grid'>"
        "<div class='pajakai-kpi highlight-amber'>"
        "<div class='pajakai-kpi-lbl'>Potongan PPh 21 (Per Penerimaan)</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(pph)}</div>"
        f"<div class='pajakai-kpi-sub'>Tarif efektif {eff_pct:.2f}% dari bruto (tanpa PTKP)</div>"
        "</div>"
        "<div class='pajakai-kpi highlight-emerald'>"
        "<div class='pajakai-kpi-lbl'>Estimasi Take-Home Pay</div>"
        f"<div class='pajakai-kpi-val'>{format_idr(thp)}</div>"
        f"<div class='pajakai-kpi-sub'>{thp_pct:.2f}% dari imbalan bruto</div>"
        "</div>"
        "</div>"
        "<div class='pajakai-bar-wrap'>"
        "<div class='pajakai-bar-track'>"
        f"<div class='pajakai-seg-thp' style='width:{thp_pct:.2f}%'></div>"
        f"<div class='pajakai-seg-tax' style='width:{tax_pct:.2f}%'></div>"
        "</div>"
        "<div class='pajakai-bar-legend'>"
        f"<span><i class='pajakai-dot pajakai-seg-thp'></i>Take-Home Pay ({thp_pct:.2f}%)</span>"
        f"<span><i class='pajakai-dot pajakai-seg-tax'></i>PPh 21 Dipotong ({tax_pct:.2f}%)</span>"
        "</div>"
        "</div>"
        "<div class='pajakai-formula-box'>"
        "<div class='pajakai-formula-lbl'>"
        "Rumus Deterministik (PMK 168/2023 Pasal 12 &amp; 16)</div>"
        f"DPP = 50% × {format_idr(bruto_dasar)} = <strong>{format_idr(dpp)}</strong><br/>"
        f"PPh 21 = Tarif Pasal 17 × {format_idr(dpp)} = <strong>{format_idr(pph)}</strong>"
        "</div>"
        "<table class='pajakai-kv-table'>"
        f"{cal_rows}"
        f"<tr><td>Imbalan Jasa Bruto</td><td>{format_idr(bruto)}</td></tr>"
        f"{deduction_row}"
        f"<tr><td>Penghasilan Bruto Dasar</td><td>{format_idr(bruto_dasar)}</td></tr>"
        f"<tr><td>DPP (50% × Bruto Dasar)</td><td>{format_idr(dpp)}</td></tr>"
        "</table>"
        f"{tier_block}"
        f"{cal_note_block}"
        f"{subjek_note_block}"
        f"<div class='pajakai-slip-note'><strong>Catatan Kepatuhan:</strong> {catatan}</div>"
        f"<div class='pajakai-slip-foot'>Dasar Hukum: {dasar}</div>"
        "</div>"
    )
