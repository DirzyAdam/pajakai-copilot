"""Observabilitas LangSmith & redaksi otomatis PII Indonesia serta API key rahasia."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from langsmith import Client, tracing_context
from langsmith.anonymizer import (
    StringNodeRule,
    create_anonymizer,
    create_secret_anonymizer,
)
from langsmith.run_helpers import get_tracing_context

from src.config import get_settings

# Pola redaksi khusus Indonesia (NPWP, NIK, email, telepon +62/08) & prefix API key
INDONESIAN_PII_AND_SECRET_RULES: list[StringNodeRule] = [
    # API Keys (Google AI Studio, Groq, OpenAI/Anthropic, LangSmith)
    {"pattern": re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "replace": "[REDACTED_GOOGLE_KEY]"},
    {"pattern": re.compile(r"\bgsk_[0-9A-Za-z_-]{20,}\b"), "replace": "[REDACTED_GROQ_KEY]"},
    {"pattern": re.compile(r"\bsk-[0-9A-Za-z_-]{20,}\b"), "replace": "[REDACTED_API_KEY]"},
    {"pattern": re.compile(r"\blsv2_[0-9A-Za-z_-]{20,}\b"), "replace": "[REDACTED_LANGSMITH_KEY]"},
    # NPWP berformat standar XX.XXX.XXX.X-XXX.XXX
    {
        "pattern": re.compile(r"\b\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}\b"),
        "replace": "[REDACTED_NPWP]",
    },
    # NPWP / NIK berlabel 15-16 digit
    {
        "pattern": re.compile(r"(?i)\b(npwp|nik)\s*[:=#-]?\s*\d{15,16}\b"),
        "replace": r"\1: [REDACTED_ID]",
    },
    # NIK 16 digit berdiri sendiri (tidak menyentuh angka Rupiah berpemisah titik)
    {"pattern": re.compile(r"(?<![.\d])\d{16}(?![.\d])"), "replace": "[REDACTED_NIK]"},
    # Email
    {
        "pattern": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "replace": "[REDACTED_EMAIL]",
    },
    # Nomor telepon Indonesia (+62 / 62 / 08 diikuti 8-12 digit, termasuk pemisah spasi/strip)
    {
        "pattern": re.compile(r"(?<!\d)(?:\+?62|0)8[1-9](?:[\s-]?\d){6,11}\b"),
        "replace": "[REDACTED_PHONE]",
    },
]

_SECRET_ANONYMIZER = create_secret_anonymizer(extra_rules=INDONESIAN_PII_AND_SECRET_RULES)
_PII_ANONYMIZER = create_anonymizer(INDONESIAN_PII_AND_SECRET_RULES)


def anonymize_payload(data: Any) -> Any:
    """Redaksi rahasia & PII Indonesia secara rekursif pada dict/list/string sebelum trace."""
    step1 = _SECRET_ANONYMIZER(data)
    return _PII_ANONYMIZER(step1)


def anonymize_text(text: str) -> str:
    """Redaksi rahasia & PII Indonesia pada string tunggal."""
    result = anonymize_payload(text)
    return str(result)


@lru_cache(maxsize=1)
def get_langsmith_client() -> Client:
    """Buat instance LangSmith Client dengan redaksi rahasia + PII Indonesia aktif."""
    settings = get_settings()
    api_key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else None
    return Client(
        api_key=api_key,
        api_url=settings.langsmith_endpoint,
        anonymizer=anonymize_payload,
    )


@contextmanager
def safe_tracing_context() -> Iterator[None]:
    """Pastikan seluruh eksekusi LangGraph memakai LangSmith Client ber-anonymizer PII."""
    settings = get_settings()
    current_ctx = get_tracing_context()
    if (
        current_ctx.get("client") is None
        and settings.langsmith_tracing
        and settings.langsmith_api_key is not None
    ):
        with tracing_context(
            client=get_langsmith_client(),
            project_name=settings.langsmith_project,
            enabled=True,
        ):
            yield
        return
    yield
