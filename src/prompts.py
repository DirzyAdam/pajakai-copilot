"""Loader dan validator struktur 7 bagian untuk berkas prompt modular di prompts/*.md."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from src.config import PROJECT_ROOT

PROMPTS_DIR = PROJECT_ROOT / "prompts"

REQUIRED_PROMPT_SECTIONS: tuple[str, ...] = (
    "# Purpose",
    "# Input Description",
    "# Output Description",
    "# Success Criteria",
    "# Instructions",
    "# Background",
    "# Examples",
)

AVAILABLE_PROMPTS: tuple[str, ...] = (
    "router",
    "sql_generator",
    "synthesizer",
    "reflector",
)


def validate_prompt_structure(prompt_text: str) -> list[str]:
    """Kembalikan daftar heading 7 bagian wajib yang belum ada pada teks prompt."""
    lines = {line.strip() for line in prompt_text.splitlines()}
    return [section for section in REQUIRED_PROMPT_SECTIONS if section not in lines]


@lru_cache(maxsize=16)
def load_prompt(name: str, prompts_dir: Path = PROMPTS_DIR) -> str:
    """Muat berkas prompts/<name>.md dan validasi kelengkapan 7 bagian standarnya."""
    prompt_path = prompts_dir / f"{name}.md"
    if not prompt_path.is_file():
        raise FileNotFoundError(f"Berkas prompt tidak ditemukan: {prompt_path}")

    content = prompt_path.read_text(encoding="utf-8").strip()
    missing = validate_prompt_structure(content)
    if missing:
        raise ValueError(
            f"Berkas prompt '{prompt_path.name}' belum lengkap 7 bagian. "
            f"Heading hilang: {missing}"
        )
    return content
