"""Command-line interface for sas-to-duckdb."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from sas_to_duckdb.parity import check_parity
from sas_to_duckdb.transpiler import transpile_sas


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sas-to-duckdb",
        description="Transpile SAS scripts to DuckDB SQL / Polars and validate numeric parity.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    tr = sub.add_parser("transpile", help="Transpile a .sas file to DuckDB SQL or Polars")
    tr.add_argument("sas_file", type=Path)
    tr.add_argument("--target", choices=("sql", "polars", "markdown"), default="markdown")
    tr.add_argument("--output", type=Path, default=None)

    pa = sub.add_parser("parity", help="Compare legacy SAS CSV export with migrated CSV output")
    pa.add_argument("legacy_csv", type=Path)
    pa.add_argument("migrated_csv", type=Path)
    pa.add_argument("--tolerance", type=float, default=1e-6)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "transpile":
        plan = transpile_sas(args.sas_file.read_text(encoding="utf-8"))
        if args.target == "sql":
            rendered = plan.combined_sql
        elif args.target == "polars":
            rendered = plan.combined_polars
        else:
            rendered = plan.to_markdown()
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
        return 0

    report = check_parity(args.legacy_csv, args.migrated_csv, tolerance=args.tolerance)
    sys.stdout.write(
        json.dumps(
            {
                "passed": report.passed,
                "legacy_rows": report.legacy_rows,
                "migrated_rows": report.migrated_rows,
                "missing_columns": report.missing_columns,
                "extra_columns": report.extra_columns,
                "columns": [asdict(c) for c in report.column_checks],
            },
            indent=2,
        )
        + "\n"
    )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
