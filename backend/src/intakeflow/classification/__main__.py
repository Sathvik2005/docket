"""CLI: ``python -m intakeflow.classification eval {classify,scenarios} --dataset DIR``.

Both subcommands score a labelled scenario dataset with the eight classification
metrics (``classify``, design doc 05) and per-scenario / per-edge-case results
(``scenarios``, design doc 08). Exit code 1 when any scenario fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from intakeflow.classification.eval import evaluate_dataset, format_report
from intakeflow.classification.profiles import DEFAULT_PROFILE_DIR, ProfileSet

DEFAULT_DATASET = Path(__file__).resolve().parents[3] / "tests" / "scenarios"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m intakeflow.classification")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("eval", help="evaluate a labelled scenario dataset")
    ev.add_argument("target", choices=["classify", "scenarios"])
    ev.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    ev.add_argument("--profiles", type=Path, default=DEFAULT_PROFILE_DIR)
    ev.add_argument("--json", type=Path, help="also write the full report as JSON")
    args = parser.parse_args(argv)

    profiles = ProfileSet.from_directory(args.profiles)
    report = evaluate_dataset(args.dataset, profiles)
    print(format_report(report))
    if args.json:
        args.json.write_text(
            json.dumps(report.as_dict(), indent=2, sort_keys=True), encoding="utf-8"
        )
    return 0 if all(s["passed"] for s in report.per_scenario) else 1


if __name__ == "__main__":
    sys.exit(main())
