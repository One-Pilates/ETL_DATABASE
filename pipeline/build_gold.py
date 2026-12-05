"""Cria gold.estudos e gold.referencias a partir da silver."""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

import duckdb

from pubmed_cache import export_cache, restore_cache

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"
TEMP_DIR = ROOT / "data" / "tmp"
REFERENCES_PATH = ROOT / "base_dados" / "study_references.txt"

INTERVENTION_TYPES = ("BEHAVIORAL", "OTHER", "PROCEDURE", "DEVICE")
GROUPS = {
    "mobilidade": (
        "mobility",
        "mobilidade",
        "joint mobiliz",
        "joint mobilis",
        "spinal mobiliz",
        "spinal mobilis",
        "soft tissue mobiliz",
        "soft tissue mobilis",
        "early mobiliz",
        "early mobilis",
        "mobilizacao articular",
        "mobilizacao precoce",
        "range of motion",
        "amplitude de movimento",
        "stretching",
        "alongamento",
        "flexibility",
        "flexibilidade",
        "exercise therapy",
        "therapeutic exercise",
        "exercicio terapeutico",
    ),
    "forca": (
        "strength",
        "resistance training",
        "weight training",
        "weightlifting",
        "fortalecimento",
        "treino de forca",
    ),
    "fisioterapia": ("physiotherap", "physical therapy", "fisioterapia"),
    "pilates": ("pilates",),
}
EXCLUDED = {
    "mobilidade": ("stem cell",),
    "forca": (
        "dosage strength",
        "low strength",
        "half strength",
        "half-strength",
        "full strength",
        "full-strength",
        "double strength",
        "extra strength",
    ),
}
REFERENCE_PRIORITY = {"RESULT": 1, "DERIVED": 2, "BACKGROUND": 3}


def fold(term: str) -> str:
    text = unicodedata.normalize("NFKD", term.lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def any_term(terms: tuple[str, ...]) -> str:
    clauses = []
    for term in terms:
        safe = fold(term).replace("'", "''")
        clauses.append(f"strpos(texto, '{safe}') > 0")
    return "(" + " OR ".join(clauses) + ")"


def predicate(name: str) -> str:
    found = any_term(GROUPS[name])
    excluded = EXCLUDED.get(name)
    if excluded:
        return f"{found} AND NOT {any_term(excluded)}"
    return found


def flags_sql() -> str:
    columns = ",\n            ".join(
        f"max(CASE WHEN {predicate(name)} THEN 1 ELSE 0 END) AS {name}"
        for name in GROUPS
    )
    types = ", ".join(f"'{kind}'" for kind in INTERVENTION_TYPES)
    groups = ",\n            ".join(
        f"CASE WHEN {name} = 1 THEN ['{name}'] ELSE [] END" for name in GROUPS
    )
    any_group = " OR ".join(f"{name} = 1" for name in GROUPS)
    return f"""
    CREATE OR REPLACE TEMP TABLE gold_ids AS
    SELECT nct_id, list_concat({groups}) AS grupos
    FROM (
        SELECT
            nct_id,
            {columns}
        FROM (
            SELECT
                nct_id,
                strip_accents(lower(
                    coalesce(unnest.name, '') || ' ' || coalesce(unnest.description, '')
                )) AS texto
            FROM silver.estudos, unnest(interventions)
            WHERE overall_status = 'COMPLETED'
              AND unnest.intervention_type IN ({types})
        )
        GROUP BY nct_id
    )
    WHERE {any_group}
    """


def priority_sql(column: str) -> str:
    cases = " ".join(
        f"WHEN '{kind}' THEN {rank}" for kind, rank in REFERENCE_PRIORITY.items()
    )
    return f"CASE {column} {cases} ELSE {len(REFERENCE_PRIORITY) + 1} END"


def references_sql() -> str:
    path = REFERENCES_PATH.as_posix().replace("'", "''")
    return f"""
    CREATE OR REPLACE TABLE gold.referencias AS
    WITH citacoes AS (
        SELECT
            upper(trim(r.nct_id)) AS nct_id,
            nullif(trim(r.pmid), '') AS pmid,
            upper(nullif(trim(r.reference_type), '')) AS reference_type
        FROM read_csv(
            '{path}',
            delim='|',
            header=true,
            quote='"',
            all_varchar=true,
            max_line_size=50000000
        ) AS r
    ),
    escolhidas AS (
        SELECT
            c.nct_id,
            c.pmid,
            c.reference_type,
            {priority_sql("c.reference_type")} AS prioridade,
            row_number() OVER (
                PARTITION BY c.nct_id, c.pmid
                ORDER BY {priority_sql("c.reference_type")}
            ) AS rn
        FROM citacoes AS c
        JOIN gold_ids AS g USING (nct_id)
        WHERE regexp_full_match(c.pmid, '[0-9]+')
    )
    SELECT
        nct_id,
        pmid,
        reference_type,
        prioridade,
        CAST(NULL AS VARCHAR) AS titulo,
        CAST(NULL AS VARCHAR) AS periodico,
        CAST(NULL AS INTEGER) AS ano,
        CAST(NULL AS VARCHAR) AS resumo,
        CAST(NULL AS VARCHAR[]) AS tipos_publicacao,
        CAST(NULL AS VARCHAR) AS doi,
        'https://pubmed.ncbi.nlm.nih.gov/' || pmid || '/' AS link_pubmed,
        'pendente' AS busca_status
    FROM escolhidas
    WHERE rn = 1
    """


def build_estudos_sql() -> str:
    return """
    CREATE OR REPLACE TABLE gold.estudos AS
    WITH artigos AS (
        SELECT nct_id, count(*) AS qtd_artigos_pubmed
        FROM gold.referencias
        GROUP BY nct_id
    )
    SELECT
        s.nct_id,
        s.brief_title,
        s.brief_summary,
        s.study_type,
        s.completion_date,
        s.enrollment,
        s.enrollment_type,
        s.allocation = 'RANDOMIZED' AS randomizado,
        s.minimum_age_years,
        s.maximum_age_years,
        s.gender,
        s.conditions,
        s.interventions,
        list_filter(
            list_distinct(list_transform(s.mesh_terms, lambda x: x.mesh_term)),
            lambda x: x IS NOT NULL
        ) AS mesh_terms,
        g.grupos,
        coalesce(a.qtd_artigos_pubmed, 0) AS qtd_artigos_pubmed,
        'https://clinicaltrials.gov/study/' || s.nct_id AS url,
        current_timestamp AS _gold_at
    FROM silver.estudos AS s
    JOIN gold_ids AS g USING (nct_id)
    LEFT JOIN artigos AS a USING (nct_id)
    """


def connect() -> duckdb.DuckDBPyConnection:
    if not DB_PATH.is_file():
        raise FileNotFoundError(DB_PATH)
    if not REFERENCES_PATH.is_file():
        raise FileNotFoundError(REFERENCES_PATH)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute("SET preserve_insertion_order=false")
    con.execute("SET threads=2")
    con.execute(f"SET temp_directory='{TEMP_DIR.as_posix()}'")
    return con


def validate(con: duckdb.DuckDBPyConnection) -> None:
    loaded = con.execute("SELECT count(*) FROM gold.estudos").fetchone()[0]
    columns = len(con.execute("SELECT * FROM gold.estudos LIMIT 0").description)
    invalid = con.execute(
        """
        SELECT count(*)
        FROM gold.estudos AS g
        JOIN silver.estudos AS s USING (nct_id)
        WHERE s.overall_status <> 'COMPLETED'
           OR g.grupos IS NULL
           OR len(g.grupos) = 0
        """
    ).fetchone()[0]
    missing = con.execute(
        """
        SELECT count(*)
        FROM gold.estudos AS g
        ANTI JOIN silver.estudos AS s ON s.nct_id = g.nct_id
        """
    ).fetchone()[0]
    orphans = con.execute(
        """
        SELECT count(*)
        FROM gold.referencias AS r
        ANTI JOIN gold.estudos AS g ON g.nct_id = r.nct_id
        """
    ).fetchone()[0]
    repeated = con.execute(
        """
        SELECT count(*) - count(DISTINCT (nct_id, pmid))
        FROM gold.referencias
        """
    ).fetchone()[0]
    print(f"gold.estudos: {loaded} linhas, {columns} colunas")
    groups = con.execute(
        """
        SELECT unnest AS grupo, count(*) AS total
        FROM gold.estudos, unnest(grupos)
        GROUP BY 1
        ORDER BY grupo
        """
    ).fetchall()
    for grupo, total in groups:
        print(f"{grupo}: {total}")
    references, with_article, by_type = con.execute(
        """
        SELECT
            (SELECT count(*) FROM gold.referencias),
            (SELECT count(*) FROM gold.estudos WHERE qtd_artigos_pubmed > 0),
            (
                SELECT string_agg(reference_type || ' ' || total, ', ' ORDER BY prioridade)
                FROM (
                    SELECT reference_type, min(prioridade) AS prioridade, count(*) AS total
                    FROM gold.referencias
                    GROUP BY reference_type
                )
            )
        """
    ).fetchone()
    print(f"gold.referencias: {references} ({by_type})")
    print(f"estudos com artigo PubMed: {with_article}")
    if loaded == 0 or invalid or missing or orphans or repeated:
        print(
            "Falha: a gold não ficou só com estudos concluídos da silver "
            "de pilates, fisioterapia, mobilidade ou força, com uma "
            "referência por (nct_id, pmid).",
            file=sys.stderr,
        )
        sys.exit(1)


def main() -> None:
    export_cache(DB_PATH)
    con = connect()
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS gold")
        con.execute("DROP TABLE IF EXISTS gold._pubmed_cache")
        print("separando estudos da gold...", flush=True)
        con.execute(flags_sql())
        print("gravando gold.referencias...", flush=True)
        con.execute(references_sql())
        print("gravando gold.estudos...", flush=True)
        con.execute(build_estudos_sql())
        restore_cache(con)
        validate(con)
    finally:
        con.close()
    print(f"banco: {DB_PATH}")


if __name__ == "__main__":
    main()
