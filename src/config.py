"""Konfigurasi terpusat PajakAI Copilot berbasis pydantic-settings dan Hybrid Model Routing."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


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

    # Resilience
    llm_timeout_seconds: int = Field(default=20, ge=5, le=120, alias="LLM_TIMEOUT_SECONDS")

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
    # Model Gemini 4 tertentu memakai fixed sampling defaults; hindari warning temperature
    uses_fixed_sampling = provider == "google_genai" and "gemini-4" in model_id
    if temperature is not None and not uses_fixed_sampling:
        init_kwargs["temperature"] = temperature
    api_key = _resolve_provider_api_key(provider, cfg, api_key_overrides)
    if api_key:
        init_kwargs["api_key"] = api_key
    return init_chat_model(**init_kwargs)


def get_fast_llm(
    *,
    temperature: float = 0.0,
    settings: Settings | None = None,
    api_key_overrides: dict[str, str] | None = None,
) -> Runnable:
    """Bangun Tier Cepat/Hemat dengan max_retries=0 dan cross-provider fallback."""
    cfg = settings or get_settings()
    primary = build_chat_model(
        cfg.fast_model_primary,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    fallback = build_chat_model(
        cfg.fast_model_fallback,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    return primary.with_fallbacks([fallback])


def get_strong_llm(
    *,
    temperature: float = 0.0,
    settings: Settings | None = None,
    api_key_overrides: dict[str, str] | None = None,
) -> Runnable:
    """Bangun Tier Penalaran Kuat dengan max_retries=0 dan cross-provider fallback."""
    cfg = settings or get_settings()
    primary = build_chat_model(
        cfg.strong_model_primary,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    fallback = build_chat_model(
        cfg.strong_model_fallback,
        temperature=temperature,
        settings=cfg,
        api_key_overrides=api_key_overrides,
    )
    return primary.with_fallbacks([fallback])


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
