"""Skrip idempoten untuk memvalidasi & mengunggah evals/golden_dataset.json ke LangSmith."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from langsmith import Client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import get_settings  # noqa: E402

DATASET_NAME = "pajakai-golden-v1"
DATASET_DESCRIPTION = (
    "Golden Dataset terkurasi (58 kasus uji) untuk PajakAI Copilot: "
    "PP 58/2023 (TER Bulanan & Harian), PMK 168/2023 (Pegawai Tetap, Tidak Tetap, & Bukan "
    "Pegawai/Freelancer + Kalender Hari Kerja), serta PMK 105/2025 (DTP 2026)."
)
GOLDEN_FILE = PROJECT_ROOT / "evals" / "golden_dataset.json"

EXPECTED_CATEGORY_COUNTS = {
    "happy_path": 26,
    "edge_case_multiturn": 16,
    "out_of_scope_retrieval_miss": 9,
    "adversarial_security": 7,
}


def load_and_validate_golden_dataset(path: Path = GOLDEN_FILE) -> list[dict[str, Any]]:
    """Muat golden_dataset.json dan pastikan komposisi tepat 58 kasus (26/16/9/7)."""
    if not path.is_file():
        raise FileNotFoundError(f"Golden dataset tidak ditemukan: {path}")

    cases: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    if len(cases) != 58:
        raise ValueError(f"Jumlah kasus uji harus tepat 58, ditemukan {len(cases)}.")

    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("Terdapat ID kasus duplikat di golden_dataset.json.")

    counts = Counter(c["category"] for c in cases)
    if dict(counts) != EXPECTED_CATEGORY_COUNTS:
        raise ValueError(
            f"Komposisi kategori tidak sesuai target {EXPECTED_CATEGORY_COUNTS}, "
            f"ditemukan {dict(counts)}."
        )

    for c in cases:
        if "query" not in c.get("inputs", {}) or not c["inputs"]["query"].strip():
            raise ValueError(f"Kasus {c['id']} tidak memiliki inputs.query yang valid.")
        if not c.get("reference_outputs"):
            raise ValueError(f"Kasus {c['id']} tidak memiliki reference_outputs.")

    return cases


def seed_langsmith_dataset(*, dry_run: bool = False) -> dict[str, Any]:
    """Unggah atau sinkronkan 58 kasus uji secara idempoten ke LangSmith (pajakai-golden-v1)."""
    cases = load_and_validate_golden_dataset()
    ci_count = sum(1 for c in cases if c.get("metadata", {}).get("ci_subset"))

    if dry_run:
        return {
            "dataset_name": DATASET_NAME,
            "total_cases": len(cases),
            "ci_subset_cases": ci_count,
            "mode": "dry-run",
        }

    settings = get_settings()
    api_key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else None
    if not api_key:
        raise RuntimeError("LANGSMITH_API_KEY belum terkonfigurasi di .env.")

    client = Client(api_key=api_key, api_url=settings.langsmith_endpoint)

    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        if (dataset.description or "").strip() != DATASET_DESCRIPTION.strip():
            patch_resp = client.request_with_retries(
                "PATCH",
                f"/datasets/{dataset.id}",
                request_kwargs={"json": {"description": DATASET_DESCRIPTION}},
            )
            patch_resp.raise_for_status()
        action = "updated"
    else:
        dataset = client.create_dataset(
            dataset_name=DATASET_NAME,
            description=DATASET_DESCRIPTION,
        )
        action = "created"

    # Sinkronisasi idempoten berdasarkan metadata.case_id
    existing_by_case_id: dict[str, Any] = {}
    for ex in client.list_examples(dataset_id=dataset.id):
        case_id = (ex.metadata or {}).get("case_id")
        if case_id:
            existing_by_case_id[case_id] = ex

    created_count = 0
    updated_count = 0
    for case in cases:
        case_id = case["id"]
        meta = {"case_id": case_id, "category": case["category"], **case.get("metadata", {})}
        if case_id in existing_by_case_id:
            ex = existing_by_case_id[case_id]
            client.update_example(
                example_id=ex.id,
                inputs=case["inputs"],
                outputs=case["reference_outputs"],
                metadata=meta,
            )
            updated_count += 1
        else:
            client.create_example(
                inputs=case["inputs"],
                outputs=case["reference_outputs"],
                metadata=meta,
                dataset_id=dataset.id,
            )
            created_count += 1

    return {
        "dataset_name": DATASET_NAME,
        "dataset_id": str(dataset.id),
        "dataset_action": action,
        "created_examples": created_count,
        "updated_examples": updated_count,
        "total_cases": len(cases),
        "ci_subset_cases": ci_count,
    }


def main() -> None:
    """Entrypoint CLI untuk memvalidasi dan menyinkronkan dataset pajakai-golden-v1."""
    parser = argparse.ArgumentParser(description="Seed dataset pajakai-golden-v1 ke LangSmith")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validasi golden_dataset.json secara lokal tanpa mengunggah ke LangSmith",
    )
    args = parser.parse_args()

    result = seed_langsmith_dataset(dry_run=args.dry_run)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
