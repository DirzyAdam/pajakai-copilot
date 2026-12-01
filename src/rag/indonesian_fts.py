"""Normalizer & Stemmer Bahasa Indonesia (PySastrawi) untuk Postgres FTS & BM25 Lokal."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

# Stopwords umum Bahasa Indonesia & kata tanya agar tidak memicu AND-trap atau noise FTS
INDONESIAN_STOPWORDS: frozenset[str] = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "pada",
        "untuk",
        "dengan",
        "adalah",
        "atau",
        "ini",
        "itu",
        "oleh",
        "sebagai",
        "dalam",
        "atas",
        "agar",
        "bila",
        "jika",
        "saya",
        "anda",
        "kamu",
        "kita",
        "kami",
        "mereka",
        "apa",
        "apakah",
        "bagaimana",
        "kenapa",
        "mengapa",
        "siapa",
        "kapan",
        "dimana",
        "berapa",
        "cara",
        "tolong",
        "bantu",
        "tidak",
        "bukan",
        "akan",
        "sudah",
        "telah",
        "harus",
        "dapat",
        "bisa",
        "juga",
        "serta",
        "secara",
        "bagi",
        "terhadap",
        "karena",
        "tentang",
        "menurut",
        "saat",
        "ketika",
        "yaitu",
        "yakni",
        "bahwa",
        "namun",
        "tetapi",
        "sehingga",
        "antara",
        "lain",
        "setiap",
        "semua",
        "suatu",
        "tersebut",
        "sebagaimana",
        "dimaksud",
    }
)

# Istilah & singkatan perpajakan yang dilindungi agar tidak dimodifikasi stemmer
PROTECTED_TAX_TOKENS: frozenset[str] = frozenset(
    {
        "pph",
        "pph21",
        "ptkp",
        "ter",
        "klu",
        "dtp",
        "thr",
        "pkp",
        "npwp",
        "nik",
        "hpp",
        "pmk",
        "pp",
        "uu",
        "djp",
        "pasal",
        "ayat",
        "huruf",
        "lampiran",
        "bruto",
        "neto",
        "bonus",
        "tantiem",
        "gratifikasi",
        "desember",
        "januari",
        "november",
        "februari",
        "maret",
        "april",
        "mei",
        "juni",
        "juli",
        "agustus",
        "september",
        "oktober",
        "tk_0",
        "tk_1",
        "tk_2",
        "tk_3",
        "k_0",
        "k_1",
        "k_2",
        "k_3",
    }
)

# Ekspansi sinonim kueri domain pajak Indonesia (digunakan hanya saat search query, bukan indexing)
TAX_SYNONYM_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "thr": ("thr", "tunjang", "hari", "raya", "bonus", "teratur"),
    "bonus": ("bonus", "tunjang", "hari", "raya", "jasa", "produksi"),
    "dtp": ("dtp", "tanggung", "perintah", "insentif", "105_2025"),
    "ter": ("ter", "tarif", "efektif", "58_2023"),
    "ptkp": ("ptkp", "hasil", "kena", "pajak"),
    "thp": ("take", "home", "pay", "terima", "bersih"),
    "klu": ("klu", "klasifikasi", "lapang", "usaha", "sektor"),
    "rekonsiliasi": ("rekonsiliasi", "akhir", "desember", "pasal", "17"),
    "freelancer": ("pegawai", "jasa", "lepas", "tenaga", "ahli", "bebas", "pasal", "16"),
    "freelance": ("pegawai", "jasa", "lepas", "tenaga", "ahli", "bebas", "pasal", "16"),
    "lepas": ("harian", "tarif", "efektif", "pegawai", "borong", "satuan", "450"),
    "harian": ("harian", "tarif", "efektif", "pegawai", "borong", "450", "2500000"),
    "borongan": ("borong", "satuan", "harian", "rata", "pegawai", "tarif", "efektif"),
    "satuan": ("satuan", "borong", "harian", "rata", "pegawai", "tarif", "efektif"),
    "konsultan": ("pegawai", "jasa", "imbal", "bebas", "pasal", "12", "pasal", "16"),
    "honor": ("honorarium", "imbal", "jasa", "pegawai", "pasal", "12", "pasal", "16"),
    "honorarium": ("honorarium", "imbal", "jasa", "pegawai", "pasal", "12", "pasal", "16"),
}

_RAW_TOKEN_RE = re.compile(r"[a-z0-9]+(?:/[a-z0-9]+)?")
_REG_NUMBER_RE = re.compile(r"^\d+_\d{4}$")
_SAFE_TSQUERY_TOKEN_RE = re.compile(r"^[a-z0-9_]+$")


@lru_cache(maxsize=1)
def _get_sastrawi_stemmer() -> Any:
    """Inisialisasi malas stemmer Nazief-Adriani PySastrawi (cached sekali per proses)."""
    from Sastrawi.Stemmer.StemmerFactory import StemmerFactory

    return StemmerFactory().create_stemmer()


@lru_cache(maxsize=8192)
def stem_indonesian_word(word: str) -> str:
    """Stem satu kata Bahasa Indonesia dengan perlindungan kosakata & nomor regulasi pajak."""
    token = word.strip().lower()
    if (
        not token
        or token in PROTECTED_TAX_TOKENS
        or token.isdigit()
        or _REG_NUMBER_RE.match(token)
        or "_" in token
        or len(token) <= 3
    ):
        return token
    stemmed = str(_get_sastrawi_stemmer().stem(token)).strip().lower()
    return stemmed if stemmed and _SAFE_TSQUERY_TOKEN_RE.match(stemmed) else token


def tokenize_indonesian_legal(
    text: str,
    *,
    expand_synonyms: bool = False,
) -> list[str]:
    """Tokenisasi, buang stopwords, & stem Bahasa Indonesia dengan menjaga nomor regulasi."""
    lowered = (text or "").lower()
    raw_tokens = _RAW_TOKEN_RE.findall(lowered)

    result: list[str] = []
    for raw in raw_tokens:
        # Ubah '/' pada nomor regulasi / kode PTKP (58/2023 -> 58_2023, tk/0 -> tk_0)
        # agar parser Postgres to_tsvector('simple', ...) & to_tsquery menyimpannya utuh
        normalized = raw.replace("/", "_")
        if len(normalized) <= 1 or normalized in INDONESIAN_STOPWORDS:
            continue

        stemmed = stem_indonesian_word(normalized)
        if not stemmed or len(stemmed) <= 1 or stemmed in INDONESIAN_STOPWORDS:
            continue

        result.append(stemmed)
        if expand_synonyms and stemmed in TAX_SYNONYM_EXPANSIONS:
            for syn in TAX_SYNONYM_EXPANSIONS[stemmed]:
                if syn != stemmed:
                    result.append(syn)

    return result


def normalize_indonesian_for_fts(text: str, *, expand_synonyms: bool = False) -> str:
    """Ubah teks Bahasa Indonesia menjadi string token ter-stem siap masuk to_tsvector('simple')."""
    return " ".join(tokenize_indonesian_legal(text, expand_synonyms=expand_synonyms))


def build_postgres_or_tsquery(query: str, *, max_terms: int = 24) -> str:
    """Bangun ekspresi Postgres to_tsquery('simple') aman berbasis OR ('|') bebas AND-trap."""
    tokens = tokenize_indonesian_legal(query, expand_synonyms=True)
    deduped: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok in seen or not _SAFE_TSQUERY_TOKEN_RE.match(tok):
            continue
        seen.add(tok)
        deduped.append(tok)
        if len(deduped) >= max_terms:
            break

    if not deduped:
        return ""
    return " | ".join(deduped)
