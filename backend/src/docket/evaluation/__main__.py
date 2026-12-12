"""CLI: ``python -m docket.evaluation run [--suite SUITE] [--json FILE]``.

SUITE is classification, fields, fields_hard or all (the default).

Runs the offline evaluation on labelled synthetic fixtures, stores the result
in `evaluation_runs` (shown by `GET /operations/metrics` under `evaluation`)
and prints the headline metrics.
"""

import argparse
import json
from pathlib import Path

import docket.models  # noqa: F401  (register every table)
from docket.core.db import get_sessionmaker
from docket.evaluation import runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docket.evaluation")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run evaluation suites and store the results")
    run.add_argument(
        "--suite", choices=["classification", "fields", "fields_hard", "all"], default="all"
    )
    run.add_argument("--dataset", type=Path, default=runner.DEFAULT_SCENARIOS)
    run.add_argument("--json", type=Path, help="also write the full reports as JSON")
    ocr = sub.add_parser("ocr", help="end-to-end accuracy with real Tesseract OCR (no database)")
    ocr.add_argument("--json", type=Path, help="write the report as JSON")
    args = parser.parse_args(argv)
    if args.command == "ocr":
        from docket.evaluation import ocr_real

        report = ocr_real.evaluate()
        if args.json:
            args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in report.items() if k != "disclaimer"}, indent=2))
        return 0
    reports = {}
    with get_sessionmaker().begin() as s:
        if args.suite in ("classification", "all"):
            reports["classification"] = runner.run_classification(s, args.dataset)
        if args.suite in ("fields", "all"):
            reports["fields"] = runner.run_fields(s)
        if args.suite in ("fields_hard", "all"):
            reports["fields_hard"] = runner.run_fields(s, "fields_hard")
        s.flush()
        for name, r in reports.items():
            print(f"{name}: {r.dataset} {r.dataset_version} ({r.system_version}) run {r.id}")
            for k, v in r.metrics.items():
                print(f"  {k}: {json.dumps(v)}")
            print(f"  note: {r.disclaimer}")
        if args.json:
            args.json.write_text(
                json.dumps({n: r.report for n, r in reports.items()}, indent=2, default=str),
                encoding="utf-8",
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
