"""Numeric and structural parity validation between legacy SAS exports and migrated DuckDB outputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import duckdb


@dataclass
class ColumnParity:
    column: str
    passed: bool
    legacy_sum: float | None = None
    migrated_sum: float | None = None
    max_abs_diff: float | None = None
    null_diff: int = 0


@dataclass
class ParityReport:
    legacy_rows: int
    migrated_rows: int
    missing_columns: list[str] = field(default_factory=list)
    extra_columns: list[str] = field(default_factory=list)
    column_checks: list[ColumnParity] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (
            self.legacy_rows == self.migrated_rows
            and not self.missing_columns
            and not self.extra_columns
            and all(c.passed for c in self.column_checks)
        )


def check_parity(
    legacy_csv: Path | str,
    migrated_csv: Path | str,
    *,
    tolerance: float = 1e-6,
) -> ParityReport:
    """Compare legacy SAS CSV output against migrated DuckDB/Polars CSV output."""
    leg = str(Path(legacy_csv)).replace("'", "''")
    mig = str(Path(migrated_csv)).replace("'", "''")
    con = duckdb.connect(database=":memory:")
    try:
        con.execute(f"CREATE VIEW legacy AS SELECT * FROM read_csv_auto('{leg}', header=true)")
        con.execute(f"CREATE VIEW migrated AS SELECT * FROM read_csv_auto('{mig}', header=true)")

        leg_rows = int(con.execute("SELECT COUNT(*) FROM legacy").fetchone()[0])
        mig_rows = int(con.execute("SELECT COUNT(*) FROM migrated").fetchone()[0])

        leg_schema = {r[0]: r[1] for r in con.execute("DESCRIBE legacy").fetchall()}
        mig_schema = {r[0]: r[1] for r in con.execute("DESCRIBE migrated").fetchall()}

        missing = [c for c in leg_schema if c not in mig_schema]
        extra = [c for c in mig_schema if c not in leg_schema]

        checks: list[ColumnParity] = []
        numeric_types = {"BIGINT", "INTEGER", "DOUBLE", "FLOAT", "DECIMAL", "HUGEINT"}
        for col, dtype in leg_schema.items():
            if col not in mig_schema:
                continue
            q = f'"{col}"'
            leg_nulls = int(con.execute(f"SELECT COUNT(*) FROM legacy WHERE {q} IS NULL").fetchone()[0])
            mig_nulls = int(con.execute(f"SELECT COUNT(*) FROM migrated WHERE {q} IS NULL").fetchone()[0])
            null_diff = abs(leg_nulls - mig_nulls)

            if any(dtype.upper().startswith(nt) for nt in numeric_types):
                leg_sum = float(con.execute(f"SELECT COALESCE(SUM({q}), 0) FROM legacy").fetchone()[0])
                mig_sum = float(con.execute(f"SELECT COALESCE(SUM({q}), 0) FROM migrated").fetchone()[0])
                diff = abs(leg_sum - mig_sum)
                checks.append(
                    ColumnParity(
                        column=col,
                        passed=(null_diff == 0 and diff <= tolerance),
                        legacy_sum=leg_sum,
                        migrated_sum=mig_sum,
                        max_abs_diff=diff,
                        null_diff=null_diff,
                    )
                )
            else:
                checks.append(
                    ColumnParity(column=col, passed=(null_diff == 0), null_diff=null_diff)
                )

        return ParityReport(
            legacy_rows=leg_rows,
            migrated_rows=mig_rows,
            missing_columns=missing,
            extra_columns=extra,
            column_checks=checks,
        )
    finally:
        con.close()
