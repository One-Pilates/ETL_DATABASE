"""Guarda os artigos PubMed já buscados num parquet e devolve pelo pmid."""

from __future__ import annotations

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
CACHE_PATH = ROOT / "data" / "pubmed_cache.parquet"
CACHED_STATUS = ("ok", "sem_resumo", "nao_encontrado")
CACHE_COLUMNS = (
    "pmid",
    "titulo",
    "periodico",
    "ano",
    "resumo",
    "tipos_publicacao",
    "doi",
    "busca_status",
)


def _quoted(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def _columns(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> set[str]:
    rows = con.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = ? AND table_name = ?
        """,
        [schema, table],
    ).fetchall()
    return {row[0] for row in rows}


def export_cache(db_path: Path) -> None:
    if not db_path.is_file():
        return
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        available = _columns(con, "gold", "referencias")
        if not available:
            return
        selected = [name for name in CACHE_COLUMNS if name in available]
        statuses = ", ".join(f"'{status}'" for status in CACHED_STATUS)
        rows = con.execute(
            f"""
            SELECT count(DISTINCT pmid)
            FROM gold.referencias
            WHERE pmid IS NOT NULL AND busca_status IN ({statuses})
            """
        ).fetchone()[0]
        if not rows:
            return
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        columns = ", ".join(selected)
        con.execute(
            f"""
            COPY (
                SELECT {columns}
                FROM (
                    SELECT
                        {columns},
                        row_number() OVER (
                            PARTITION BY pmid
                            ORDER BY (busca_status = 'ok') DESC
                        ) AS rn
                    FROM gold.referencias
                    WHERE pmid IS NOT NULL AND busca_status IN ({statuses})
                )
                WHERE rn = 1
            ) TO '{_quoted(CACHE_PATH)}' (FORMAT PARQUET)
            """
        )
    finally:
        con.close()
    print(f"cache PubMed: {rows} pmids em {CACHE_PATH}", flush=True)


def restore_cache(con: duckdb.DuckDBPyConnection) -> None:
    if not CACHE_PATH.is_file():
        return
    source = _quoted(CACHE_PATH)
    cached = {
        row[0]
        for row in con.execute(
            f"DESCRIBE SELECT * FROM read_parquet('{source}')"
        ).fetchall()
    }
    missing = [name for name in CACHE_COLUMNS if name not in cached]
    if missing:
        print(
            "cache PubMed sem " + ", ".join(missing)
            + ". Os PMIDs serão buscados de novo.",
            flush=True,
        )
        return
    print("devolvendo cache PubMed pelo pmid...", flush=True)
    con.execute(
        f"""
        UPDATE gold.referencias AS r
        SET titulo = c.titulo,
            periodico = c.periodico,
            ano = c.ano,
            resumo = c.resumo,
            tipos_publicacao = c.tipos_publicacao,
            doi = c.doi,
            busca_status = c.busca_status
        FROM read_parquet('{source}') AS c
        WHERE r.pmid = c.pmid
        """
    )
