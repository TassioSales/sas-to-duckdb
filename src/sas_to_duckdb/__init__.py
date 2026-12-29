"""sas-to-duckdb: Legacy SAS analyzer, transpiler to DuckDB SQL / Polars, and parity checker."""

from sas_to_duckdb.parity import ParityReport, check_parity
from sas_to_duckdb.transpiler import MigrationPlan, transpile_sas

__all__ = ["MigrationPlan", "ParityReport", "check_parity", "transpile_sas"]
__version__ = "0.1.0"
