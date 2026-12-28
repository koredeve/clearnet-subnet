#!/usr/bin/env python3
"""Seed local data/rounds.jsonl from the committed 20-round verified snapshot.

The local FastAPI gateway resumes round numbering from `data/rounds.jsonl`
(gitignored). Running this first resets it to the same 20 verified rounds shown
in `dashboard/public/verified-telemetry.json`, so the two live clicks in the
demo recorder produce `round_021` and `round_022`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = ROOT / "dashboard" / "public" / "verified-telemetry.json"
DEFAULT_OUTPUT = ROOT / "data" / "rounds.jsonl"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT, help="Verified telemetry snapshot JSON")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Telemetry JSONL to write")
    args = parser.parse_args()

    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    rounds = snapshot.get("rounds")
    if not isinstance(rounds, list) or not rounds:
        raise SystemExit(f"No rounds found in {args.snapshot}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as fh:
        for row in rounds:
            fh.write(json.dumps(row) + "\n")
    try:
        shown = args.output.resolve().relative_to(ROOT)
    except ValueError:
        shown = args.output
    print(f"Wrote {len(rounds)} verified rounds to {shown}")


if __name__ == "__main__":
    main()
