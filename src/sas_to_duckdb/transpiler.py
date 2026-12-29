"""Parse common SAS procedures and DATA steps into DuckDB SQL and Polars Python."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_PROC_SQL_RE = re.compile(r"PROC\s+SQL\s*;(.*?)QUIT\s*;", re.IGNORECASE | re.DOTALL)
_DATA_STEP_RE = re.compile(
    r"DATA\s+([A-Za-z0-9_.]+)\s*;(.*?)RUN\s*;", re.IGNORECASE | re.DOTALL
)
_PROC_SORT_RE = re.compile(
    r"PROC\s+SORT\s+([^;]*);(.*?)RUN\s*;", re.IGNORECASE | re.DOTALL
)
_PROC_MEANS_RE = re.compile(
    r"PROC\s+MEANS\s+([^;]*);(.*?)RUN\s*;", re.IGNORECASE | re.DOTALL
)
_PROC_FREQ_RE = re.compile(
    r"PROC\s+FREQ\s+([^;]*);(.*?)RUN\s*;", re.IGNORECASE | re.DOTALL
)
_MACRO_RE = re.compile(r"%(?:MACRO|LET|IF|DO|INCLUDE)\b", re.IGNORECASE)


@dataclass
class ConvertedBlock:
    kind: str
    target_table: str
    duckdb_sql: str
    polars_python: str
    notes: list[str] = field(default_factory=list)


@dataclass
class MigrationPlan:
    blocks: list[ConvertedBlock] = field(default_factory=list)
    manual_review_flags: list[str] = field(default_factory=list)

    @property
    def combined_sql(self) -> str:
        return "\n\n".join(b.duckdb_sql for b in self.blocks) + ("\n" if self.blocks else "")

    @property
    def combined_polars(self) -> str:
        header = ["import polars as pl", ""]
        body = [b.polars_python for b in self.blocks]
        return "\n\n".join(header + body) + "\n"

    def to_markdown(self) -> str:
        lines = [
            "# SAS -> DuckDB / Polars Migration Plan",
            "",
            f"- **Converted blocks:** `{len(self.blocks)}`",
            f"- **Manual review flags:** `{len(self.manual_review_flags)}`",
            "",
        ]
        if self.manual_review_flags:
            lines.append("## Items Requiring Manual Review")
            for flag in self.manual_review_flags:
                lines.append(f"- {flag}")
            lines.append("")
        for idx, b in enumerate(self.blocks, start=1):
            lines.append(f"## Block {idx}: `{b.kind}` -> `{b.target_table}`")
            lines.extend(["", "```sql", b.duckdb_sql, "```", "", "```python", b.polars_python, "```", ""])
        return "\n".join(lines)


def _clean_table(name: str) -> str:
    return name.strip().split(".")[-1]


def _extract_opt(header: str, key: str) -> str | None:
    m = re.search(rf"\b{key}\s*=\s*([A-Za-z0-9_.]+)", header, re.IGNORECASE)
    return _clean_table(m.group(1)) if m else None


def _convert_data_step(target: str, body: str) -> ConvertedBlock:
    out_table = _clean_table(target)
    set_m = re.search(r"\bSET\s+([A-Za-z0-9_.]+)\s*;", body, re.IGNORECASE)
    src_table = _clean_table(set_m.group(1)) if set_m else "input_table"

    where_m = re.search(r"\bWHERE\s+([^;]+);", body, re.IGNORECASE)
    where_clause = where_m.group(1).strip() if where_m else None

    keep_m = re.search(r"\bKEEP\s+([^;]+);", body, re.IGNORECASE)
    drop_m = re.search(r"\bDROP\s+([^;]+);", body, re.IGNORECASE)
    keep_cols = keep_m.group(1).split() if keep_m else []
    drop_cols = drop_m.group(1).split() if drop_m else []

    computed_sql: list[str] = []
    computed_pl: list[str] = []
    for m in re.finditer(
        r"\bIF\s+(.+?)\s+THEN\s+([A-Za-z_]\w*)\s*=\s*([^;]+?)\s*;\s*ELSE\s+\2\s*=\s*([^;]+?)\s*;",
        body,
        re.IGNORECASE | re.DOTALL,
    ):
        cond, col, then_val, else_val = (g.strip() for g in m.groups())
        computed_sql.append(f"CASE WHEN {cond} THEN {then_val} ELSE {else_val} END AS {col}")
        computed_pl.append(
            f"pl.when(pl.sql_expr({cond!r})).then(pl.lit({then_val}))"
            f".otherwise(pl.lit({else_val})).alias({col!r})"
        )

    if keep_cols:
        select_list = ", ".join(keep_cols + computed_sql)
    elif drop_cols:
        excluded = ", ".join(drop_cols)
        extra = f", {', '.join(computed_sql)}" if computed_sql else ""
        select_list = f"* EXCLUDE ({excluded}){extra}"
    else:
        extra = f", {', '.join(computed_sql)}" if computed_sql else ""
        select_list = f"*{extra}"

    sql = f"CREATE OR REPLACE TABLE {out_table} AS\nSELECT {select_list}\nFROM {src_table}"
    if where_clause:
        sql += f"\nWHERE {where_clause}"
    sql += ";"

    pl_lines = [f"{out_table} = {src_table}"]
    if where_clause:
        pl_lines.append(f"    .filter(pl.sql_expr({where_clause!r}))")
    if computed_pl:
        pl_lines.append(f"    .with_columns([{', '.join(computed_pl)}])")
    if keep_cols:
        pl_lines.append(f"    .select({keep_cols!r})")
    elif drop_cols:
        pl_lines.append(f"    .drop({drop_cols!r})")

    return ConvertedBlock(
        kind="DATA STEP",
        target_table=out_table,
        duckdb_sql=sql,
        polars_python="\n".join(pl_lines),
    )


def _convert_proc_sql(body: str) -> ConvertedBlock:
    cleaned = re.sub(
        r"\bCREATE\s+TABLE\s+[A-Za-z0-9_]+\.([A-Za-z0-9_]+)",
        r"CREATE OR REPLACE TABLE \1",
        body.strip(),
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bCALCULATED\s+", "", cleaned, flags=re.IGNORECASE)
    m = re.search(r"TABLE\s+([A-Za-z0-9_]+)", cleaned, re.IGNORECASE)
    target = m.group(1) if m else "proc_sql_result"
    if not cleaned.endswith(";"):
        cleaned += ";"
    polars_code = f"# Execute DuckDB SQL or translate via pl.SQLContext\n# Target: {target}"
    return ConvertedBlock(
        kind="PROC SQL",
        target_table=target,
        duckdb_sql=cleaned,
        polars_python=polars_code,
    )


def _convert_proc_sort(header: str, body: str) -> ConvertedBlock:
    src = _extract_opt(header, "DATA") or "input_table"
    out = _extract_opt(header, "OUT") or src
    nodup = bool(re.search(r"\bNODUPKEY\b", header, re.IGNORECASE))
    by_m = re.search(r"\bBY\s+([^;]+);", body, re.IGNORECASE)
    by_cols = by_m.group(1).split() if by_m else []

    order_expr = ", ".join(by_cols) if by_cols else "1"
    if nodup and by_cols:
        sql = (
            f"CREATE OR REPLACE TABLE {out} AS\n"
            f"SELECT * FROM {src}\n"
            f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {order_expr} ORDER BY {order_expr}) = 1;"
        )
        pl_code = f"{out} = {src}.sort({by_cols!r}).unique(subset={by_cols!r}, keep='first')"
    else:
        sql = f"CREATE OR REPLACE TABLE {out} AS\nSELECT * FROM {src}\nORDER BY {order_expr};"
        pl_code = f"{out} = {src}.sort({by_cols!r})"
    return ConvertedBlock(kind="PROC SORT", target_table=out, duckdb_sql=sql, polars_python=pl_code)


def _convert_proc_means(header: str, body: str) -> ConvertedBlock:
    src = _extract_opt(header, "DATA") or "input_table"
    class_m = re.search(r"\bCLASS\s+([^;]+);", body, re.IGNORECASE)
    var_m = re.search(r"\bVAR\s+([^;]+);", body, re.IGNORECASE)
    class_cols = class_m.group(1).split() if class_m else []
    var_cols = var_m.group(1).split() if var_m else ["valor"]

    aggs_sql = []
    aggs_pl = []
    for col in var_cols:
        aggs_sql.extend(
            [
                f"COUNT({col}) AS {col}_n",
                f"AVG({col}) AS {col}_mean",
                f"MIN({col}) AS {col}_min",
                f"MAX({col}) AS {col}_max",
                f"SUM({col}) AS {col}_sum",
            ]
        )
        aggs_pl.append(
            f"pl.col({col!r}).count().alias('{col}_n'), "
            f"pl.col({col!r}).mean().alias('{col}_mean'), "
            f"pl.col({col!r}).sum().alias('{col}_sum')"
        )
    select_prefix = (", ".join(class_cols) + ", ") if class_cols else ""
    group_clause = f"\nGROUP BY {', '.join(class_cols)}" if class_cols else ""
    sql = (
        f"CREATE OR REPLACE TABLE {src}_means AS\n"
        f"SELECT {select_prefix}{', '.join(aggs_sql)}\n"
        f"FROM {src}{group_clause};"
    )
    if class_cols:
        pl_code = f"{src}_means = {src}.group_by({class_cols!r}).agg([{', '.join(aggs_pl)}])"
    else:
        pl_code = f"{src}_means = {src}.select([{', '.join(aggs_pl)}])"
    return ConvertedBlock(
        kind="PROC MEANS", target_table=f"{src}_means", duckdb_sql=sql, polars_python=pl_code
    )


def _convert_proc_freq(header: str, body: str) -> ConvertedBlock:
    src = _extract_opt(header, "DATA") or "input_table"
    tbl_m = re.search(r"\bTABLES\s+([^;/]+)", body, re.IGNORECASE)
    cols = [c.strip() for c in tbl_m.group(1).split("*")] if tbl_m else ["categoria"]
    cols_sql = ", ".join(cols)
    sql = (
        f"CREATE OR REPLACE TABLE {src}_freq AS\n"
        f"SELECT {cols_sql}, COUNT(*) AS freq, "
        f"ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct\n"
        f"FROM {src}\nGROUP BY {cols_sql}\nORDER BY freq DESC;"
    )
    pl_code = (
        f"{src}_freq = (\n"
        f"    {src}.group_by({cols!r}).len(name='freq')\n"
        f"    .with_columns((pl.col('freq') / pl.col('freq').sum() * 100).round(2).alias('pct'))\n"
        f"    .sort('freq', descending=True)\n"
        f")"
    )
    return ConvertedBlock(
        kind="PROC FREQ", target_table=f"{src}_freq", duckdb_sql=sql, polars_python=pl_code
    )


def transpile_sas(sas_source: str) -> MigrationPlan:
    """Parse a SAS script and emit ordered DuckDB SQL + Polars migration blocks."""
    cleaned = _BLOCK_COMMENT_RE.sub("", sas_source)
    plan = MigrationPlan()

    macros = sorted({m.group(0).upper() for m in _MACRO_RE.finditer(cleaned)})
    if macros:
        plan.manual_review_flags.append(
            f"SAS macro directives detected ({', '.join(macros)}): resolve macro parameters before production cutover."
        )
    if re.search(r"\bRETAIN\b|\bFIRST\.", cleaned, re.IGNORECASE):
        plan.manual_review_flags.append(
            "Stateful DATA STEP construct (`RETAIN` / `FIRST.`) detected: rewrite with SQL window functions."
        )

    matches: list[tuple[int, ConvertedBlock]] = []
    for m in _DATA_STEP_RE.finditer(cleaned):
        matches.append((m.start(), _convert_data_step(m.group(1), m.group(2))))
    for m in _PROC_SQL_RE.finditer(cleaned):
        matches.append((m.start(), _convert_proc_sql(m.group(1))))
    for m in _PROC_SORT_RE.finditer(cleaned):
        matches.append((m.start(), _convert_proc_sort(m.group(1), m.group(2))))
    for m in _PROC_MEANS_RE.finditer(cleaned):
        matches.append((m.start(), _convert_proc_means(m.group(1), m.group(2))))
    for m in _PROC_FREQ_RE.finditer(cleaned):
        matches.append((m.start(), _convert_proc_freq(m.group(1), m.group(2))))

    matches.sort(key=lambda pair: pair[0])
    plan.blocks = [block for _, block in matches]
    return plan
