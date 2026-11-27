"""Build data/reference_index.jsonl from the 45 training pairs.

Validation / holdout ids are excluded. Unchanged hashes are reused.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reference_index import INDEX_PATH, build_reference_index, validation_ids  # noqa: E402


def main() -> None:
    rebuild = "--rebuild" in sys.argv
    records = build_reference_index(rebuild=rebuild)
    blocked = validation_ids()
    leaked = [r["export_id"] for r in records if r["export_id"] in blocked]
    print(f"records {len(records)}")
    print(f"validation_excluded {len(blocked)}")
    print(f"leaked {leaked}")
    print(f"path {INDEX_PATH}")
    if leaked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
