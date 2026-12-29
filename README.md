# sas-to-duckdb

Analisador, transpilador e validador de paridade numérica para migração de pipelines legados **SAS** (`DATA STEP`, `PROC SQL`, `PROC SORT NODUPKEY`, `PROC MEANS` e `PROC FREQ`) para **DuckDB SQL** e **Polars Python**.

```mermaid
flowchart LR
    A["Script .sas legado"] --> B["Parser & Analisador de Macros"]
    B --> C["DuckDB SQL executável"]
    B --> D["Código Polars Python"]
    B --> E["Alertas de Revisão (%LET/%MACRO/RETAIN)"]
    C & D --> F["Validador de Paridade (Legado x Migrado)"]
```

## O que converte

| Bloco SAS | Saída DuckDB SQL | Saída Polars |
| :--- | :--- | :--- |
| `DATA ... SET ... WHERE ... IF/THEN/ELSE ... KEEP/DROP` | `CREATE OR REPLACE TABLE ... CASE WHEN ...` | `.filter().with_columns().select()` |
| `PROC SORT ... NODUPKEY; BY ...;` | `QUALIFY ROW_NUMBER() OVER (...) = 1` | `.sort().unique(keep='first')` |
| `PROC MEANS; CLASS ...; VAR ...;` | `COUNT / AVG / MIN / MAX / SUM` + `GROUP BY` | `.group_by().agg(...)` |
| `PROC FREQ; TABLES a*b;` | Frequência absoluta e `%` com window function | `.group_by().len()` + `%` |
| `PROC SQL; CREATE TABLE ...; QUIT;` | SQL compatível com DuckDB (remove `CALCULATED` e libnames) | Pronto para `pl.SQLContext` |

## Uso

```bash
pip install -e ".[dev]"
sas-to-duckdb transpile examples/carteira_credito.sas --target sql
sas-to-duckdb transpile examples/carteira_credito.sas --target polars
sas-to-duckdb parity export_sas.csv export_duckdb.csv --tolerance 1e-4
```

## Licença

MIT — Tássio Sales
