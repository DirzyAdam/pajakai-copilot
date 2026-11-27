"""Konfigurasi terpusat PajakAI Copilot berbasis pydantic-settings dan Hybrid Model Routing."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Pool model Groq lintas-bucket (masing-masing 8.000 TPM & 200.000 TPD independen)
GROQ_FALLBACK_POOL: tuple[str, ...] = (
    "groq:openai/gpt-oss-120b",
    "groq:qwen/qwen3.8-27b",
    "groq:openai/gpt-oss-20b",
)

_GEMINI_CHAT_COOLDOWN_UNTIL: float = 0.0
_GEMINI_COOLDOWN_SECONDS: float = 45.0


def is_gemini_circuit_open() -> bool:
    """Cek apakah circuit breaker Gemini sedang terbuka akibat 429 RESOURCE_EXHAUSTED."""
    return time.monotonic() < _GEMINI_CHAT_COOLDOWN_UNTIL


def trip_gemini_circuit_breaker(cooldown_sec: float = _GEMINI_COOLDOWN_SECONDS) -> None:
    """Buka circuit breaker Gemini selama cooldown_sec agar langsung failover ke Groq."""
    global _GEMINI_CHAT_COOLDOWN_UNTIL
    _GEMINI_CHAT_COOLDOWN_UNTIL = max(_GEMINI_CHAT_COOLDOWN_UNTIL, time.monotonic() + cooldown_sec)


class _GeminiRateLimitCircuitCallback(BaseCallbackHandler):
    """Callback ringan untuk mendeteksi 429 pada primary Gemini sebelum fallback dijalankan."""

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> Any:
        """Aktifkan circuit breaker bila respons Google GenAI mengembalikan error 429/kuota."""
        msg = str(error).upper()
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "SPENDING CAP" in msg:
            trip_gemini_circuit_breaker()


class Settings(BaseSettings):
    """Pengaturan aplikasi yang dimuat dari environment variables dan file .env."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # API Keys (SecretStr mencegah rahasia tercetak di log/repr)
    google_api_key: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")
    groq_api_key: SecretStr | None = Field(default=None, alias="GROQ_API_KEY")

    # Hybrid Model Routing (<provider>:<model_id>)
    # Primary: Gemini 4 Hydrogen (stabil & bebas bottleneck TPM) | Fallback: Groq (cross-provider)
    fast_model_primary: str = Field(
        default="google_genai:models/gemini-4-hydrogen",
        alias="FAST_MODEL_PRIMARY",
    )
    fast_model_fallback: str = Field(
        default="groq:openai/gpt-oss-120b",
        alias="FAST_MODEL_FALLBACK",
    )
    strong_model_primary: str = Field(
        default="google_genai:models/gemini-4-hydrogen",
        alias="STRONG_MODEL_PRIMARY",
    )
    strong_model_fallback: str = Field(
        default="groq:openai/gpt-oss-120b",
        alias="STRONG_MODEL_FALLBACK",
    )

    # Embeddings
    embedding_model: str = Field(default="gemini-embedding-001", alias="EMBEDDING_MODEL")
    embedding_dimensions: int = Field(default=768, alias="EMBEDDING_DIMENSIONS")

    # Resilience & Thinking Control
    llm_timeout_seconds: int = Field(default=30, ge=5, le=120, alias="LLM_TIMEOUT_SECONDS")
    gemini_reasoning_effort: str = Field(default="low", alias="GEMINI_REASONING_EFFORT")

    # LangSmith Observability
    langsmith_tracing: bool = Field(default=True, alias="LANGSMITH_TRACING")
    langsmith_endpoint: str = Field(
        default="https://api.smith.langchain.com",
        alias="LANGSMITH_ENDPOINT",
    )
    langsmith_api_key: SecretStr | None = Field(default=None, alias="LANGSMITH_API_KEY")
    langsmith_project: str = Field(default="pajakai-copilot", alias="LANGSMITH_PROJECT")

    # Persistence (Neon Postgres untuk produksi; fallback SQLite jika kosong)
    database_url: SecretStr | None = Field(default=None, alias="DATABASE_URL")
    database_direct_url: SecretStr | None = Field(default=None, alias="DATABASE_DIRECT_URL")

    # Application Paths & Metadata
    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    sqlite_db_path: Path = Field(default=Path("data/pajak.db"), alias="SQLITE_DB_PATH")
    faiss_index_path: Path = Field(default=Path("data/faiss_index"), alias="FAISS_INDEX_PATH")
    local_checkpoint_db_path: Path = Field(
        default=Path("data/checkpoints.db"),
        alias="LOCAL_CHECKPOINT_DB_PATH",
    )

    # UI, Queue & Public Demo Rate Limiting (Fase 4)
    rate_limit_per_ip_per_hour: int = Field(
        default=15,
        ge=1,
        le=1000,
        alias="RATE_LIMIT_PER_IP_PER_HOUR",
    )
    byok_rate_limit_per_ip_per_hour: int = Field(
        default=60,
        ge=1,
        le=2000,
        alias="BYOK_RATE_LIMIT_PER_IP_PER_HOUR",
    )
    gradio_queue_max_size: int = Field(
        default=15,
        ge=1,
        le=200,
        alias="GRADIO_QUEUE_MAX_SIZE",
    )
    gradio_concurrency_limit: int = Field(
        default=5,
        ge=1,
        le=50,
        alias="GRADIO_CONCURRENCY_LIMIT",
    )
    trust_proxy_headers: bool = Field(
        default=False,
        alias="TRUST_PROXY_HEADERS",
    )


def parse_model_spec(model_spec: str) -> tuple[str, str]:
    """Pisahkan '<model_provider>:<model_id>' secara aman untuk model ID yang mengandung '/'."""
    if ":" not in model_spec:
        raise ValueError(
            f"Format model spec tidak valid: '{model_spec}'. "
            "Gunakan format '<model_provider>:<model_id>', "
            "mis. 'google_genai:models/gemini-4-hydrogen' atau 'groq:openai/gpt-oss-120b'."
        )
    provider, model_id = model_spec.split(":", 1)
    provider = provider.strip()
    model_id = model_id.strip()
    if not provider or not model_id:
        raise ValueError(f"Provider dan model ID tidak boleh kosong pada '{model_spec}'.")
    return provider, model_id


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Muat .env ke environment (tanpa menimpa variabel OS) dan kembalikan instance Settings."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return Settings()


def _resolve_provider_api_key(
    provider: str,
    settings: Settings,
    api_key_overrides: dict[str, str] | None = None,
) -> str | None:
    """Ambil API key yang sesuai untuk provider tertentu (mendukung BYOK override)."""
    if api_key_overrides and provider in api_key_overrides and api_key_overrides[provider]:
        return api_key_overrides[provider]
    if provider == "google_genai" and settings.google_api_key:
        return settings.google_api_key.get_secret_value()
    if provider == "groq" and settings.groq_api_key:
        return settings.groq_api_key.get_secret_value()
    return None


def build_chat_model(
    model_spec: str,
    *,
    temperature: float | None = 0.0,
    timeout: int | None = None,
    max_retries: int = 0,
    settings: Settings | None = None,
    api_key_overrides: dict[str, str] | None = None,
    **kwargs: Any,
) -> BaseChatModel:
    """Inisialisasi satu chat model dari spec '<provider>:<model_id>' dengan max_retries=0."""
    cfg = settings or get_settings()
    provider, model_id = parse_model_spec(model_spec)
    init_kwargs: dict[str, Any] = {
        "model": model_id,
        "model_provider": provider,
        "timeout": timeout if timeout is not None else cfg.llm_timeout_seconds,
        "max_retries": max_retries,
        **kwargs,
    }
    # Model Gemini 4 memakai fixed sampling & default thinking yang boros token/latensi;
    # kunci reasoning_effort='low' (default) agar hemat ~85% reasoning tokens & ~5x lebih cepat.
    uses_gemini4 = provider == "google_genai" and "gemini-4" in model_id
    if temperature is not None and not uses_gemini4:
        init_kwargs["temperature"] = temperature
    if uses_gemini4 and not any(
        k in init_kwargs for k in ("reasoning_effort", "thinking_budget", "thinking_config")
    ):
        init_kwargs["reasoning_effort"] = cfg.gemini_reasoning_effort
    if provider == "google_genai":
        existing_cbs = list(init_kwargs.get("callbacks") or [])
        existing_cbs.append(_GeminiRateLimitCircuitCallback())
        init_kwargs["callbacks"] = existing_cbs
    api_key = _resolve_provider_api_key(provider, cfg, api_key_overrides)
    if api_key:
        init_kwargs["api_key"] = api_key
    return init_chat_model(**init_kwargs)


def _build_fallback_models(
    primary_spec: str,
    preferred_fallback_spec: str,
    *,
    temperature: float,
    settings: Settings,
    api_key_overrides: dict[str, str] | None = None,
) -> list[BaseChatModel]:
    """Bangun rantai fallback multi-model Groq (24.000 TPM gabungan) tanpa duplikasi."""
    specs: list[str] = []
    for candidate in (preferred_fallback_spec, *GROQ_FALLBACK_POOL):
        if candidate and candidate != primary_spec and candidate not in specs:
            specs.append(candidate)
    return [
        build_chat_model(
            spec,
            temperature=temperature,
            settings=settings,
            api_key_overrides=api_key_overrides,
        )
        for spec in specs
    ]


def get_fast_llm(
    *,
    temperature: float = 0.0,
    settings: Settings | None = None,
    api_key_overrides: dict[str, str] | None = None,
) -> Runnable:
    """Bangun Tier Cepat dengan circuit breaker Gemini & menghormati FAST_MODEL_FALLBACK utama."""
    cfg = settings or get_settings()
    primary = build_chat_model(
        cfg.fast_model_primary,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    fallbacks = _build_fallback_models(
        cfg.fast_model_primary,
        cfg.fast_model_fallback,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    if is_gemini_circuit_open() and fallbacks:
        return fallbacks[0].with_fallbacks([*fallbacks[1:], primary])
    return primary.with_fallbacks(fallbacks)


def get_strong_llm(
    *,
    temperature: float = 0.0,
    settings: Settings | None = None,
    api_key_overrides: dict[str, str] | None = None,
) -> Runnable:
    """Bangun Tier Kuat dengan circuit breaker Gemini & menghormati STRONG_MODEL_FALLBACK utama."""
    cfg = settings or get_settings()
    primary = build_chat_model(
        cfg.strong_model_primary,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    fallbacks = _build_fallback_models(
        cfg.strong_model_primary,
        cfg.strong_model_fallback,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    if is_gemini_circuit_open() and fallbacks:
        return fallbacks[0].with_fallbacks([*fallbacks[1:], primary])
    return primary.with_fallbacks(fallbacks)


def get_embeddings(
    *,
    task_type: str | None = None,
    settings: Settings | None = None,
    api_key_override: str | None = None,
) -> Embeddings:
    """Inisialisasi model embedding Google Gemini (gemini-embedding-001) untuk Semantic RAG."""
    cfg = settings or get_settings()
    api_key = api_key_override or (
        cfg.google_api_key.get_secret_value() if cfg.google_api_key else None
    )
    kwargs: dict[str, Any] = {
        "model": cfg.embedding_model,
        "output_dimensionality": cfg.embedding_dimensions,
    }
    if task_type:
        kwargs["task_type"] = task_type
    if api_key:
        kwargs["google_api_key"] = api_key
    return GoogleGenerativeAIEmbeddings(**kwargs)
