"""Tests for sas-to-duckdb transpiler, DuckDB execution, parity checker, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from sas_to_duckdb.cli import main
from sas_to_duckdb.parity import check_parity
from sas_to_duckdb.transpiler import transpile_sas

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_transpiles_all_five_sas_constructs_and_flags_macros():
    source = (EXAMPLES / "carteira_credito.sas").read_text(encoding="utf-8")
    plan = transpile_sas(source)
    assert [b.kind for b in plan.blocks] == [
        "DATA STEP",
        "PROC SORT",
        "PROC MEANS",
        "PROC FREQ",
        "PROC SQL",
    ]
    assert len(plan.manual_review_flags) == 1
    assert "%LET" in plan.manual_review_flags[0]
    assert "QUALIFY ROW_NUMBER()" in plan.combined_sql
    assert "CASE WHEN dias_atraso > 90 THEN 'ALTO' ELSE 'NORMAL' END AS faixa_risco" in plan.combined_sql
    assert "import polars as pl" in plan.combined_polars


def test_generated_duckdb_sql_executes_end_to_end():
    source = (EXAMPLES / "carteira_credito.sas").read_text(encoding="utf-8")
    plan = transpile_sas(source)

    con = duckdb.connect(database=":memory:")
    try:
        con.execute(
            """
            CREATE TABLE carteira_contratos AS
            SELECT * FROM (VALUES
                (1, 10, 'DF', 1000.0, 120, 'ATIVO'),
                (1, 10, 'DF', 1000.0, 120, 'ATIVO'),
                (2, 20, 'SP', 500.0, 10, 'ATIVO'),
                (3, 30, 'RJ', 0.0, 0, 'QUITADO')
            ) AS t(contrato_id, cliente_id, uf, saldo_devedor, dias_atraso, status);
            """
        )
        for block in plan.blocks:
            con.execute(block.duckdb_sql)
        rows = con.execute("SELECT uf, qtd_contratos, total_saldo FROM resumo_uf ORDER BY uf").fetchall()
        assert rows == [("DF", 1, 1000.0), ("SP", 1, 500.0)]
    finally:
        con.close()


def test_parity_validator_passes_within_tolerance_and_detects_drift(tmp_path: Path):
    legacy = tmp_path / "legacy.csv"
    migrated_ok = tmp_path / "migrated_ok.csv"
    migrated_bad = tmp_path / "migrated_bad.csv"

    legacy.write_text("uf,total\nDF,1000.00\nSP,500.00\n", encoding="utf-8")
    migrated_ok.write_text("uf,total\nDF,1000.0000001\nSP,500.00\n", encoding="utf-8")
    migrated_bad.write_text("uf,total\nDF,1050.00\nSP,500.00\n", encoding="utf-8")

    ok = check_parity(legacy, migrated_ok, tolerance=1e-4)
    assert ok.passed is True

    bad = check_parity(legacy, migrated_bad, tolerance=1e-4)
    assert bad.passed is False
    assert bad.column_checks[1].max_abs_diff == pytest.approx(50.0)


def test_cli_transpile_and_parity(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    rc = main(["transpile", str(EXAMPLES / "carteira_credito.sas"), "--target", "sql"])
    assert rc == 0
    assert "CREATE OR REPLACE TABLE carteira_filtrada" in capsys.readouterr().out

    a = tmp_path / "a.csv"
    b = tmp_path / "b.csv"
    a.write_text("id,val\n1,10.5\n", encoding="utf-8")
    b.write_text("id,val\n1,10.5\n", encoding="utf-8")
    rc2 = main(["parity", str(a), str(b)])
    assert rc2 == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True
