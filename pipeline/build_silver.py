"""Higieniza raw.estudos e grava silver.estudos e silver.qualidade."""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"
TEMP_DIR = ROOT / "data" / "tmp"

PHASE_ORDER = (
    "EARLY_PHASE1",
    "PHASE1",
    "PHASE2",
    "PHASE3",
    "PHASE4",
    "NA",
)
AGE_UNITS = ("year", "month", "week", "day", "hour", "minute")

DATE_COLS = (
    "start_date",
    "completion_date",
    "primary_completion_date",
)
INT_COLS = (
    "enrollment",
    "number_of_arms",
)
AGE_NUM_COLS = (
    "minimum_age_num",
    "maximum_age_num",
)
BOOL_COLS = (
    "were_results_reported",
    "healthy_volunteers",
    "adult",
    "child",
    "older_adult",
)
CODE_COLS = (
    "start_date_type",
    "completion_date_type",
    "primary_completion_date_type",
    "study_type",
    "overall_status",
    "last_known_status",
    "phase",
    "enrollment_type",
    "allocation",
    "intervention_model",
    "primary_purpose",
    "masking",
    "gender",
)
RICH_COLS = (
    "criteria",
    "brief_summary",
)
TEXT_COLS = (
    "brief_title",
    "official_title",
    "why_stopped",
)
DATE_TYPE_PAIRS = (
    ("start_date", "start_date_type"),
    ("completion_date", "completion_date_type"),
    ("primary_completion_date", "primary_completion_date_type"),
)


def blank(expr: str) -> str:
    return f"nullif(trim({expr}), '')"


def code(expr: str) -> str:
    return f"upper({blank(expr)})"


def rich(expr: str) -> str:
    return (
        "replace(replace(replace("
        f"{blank(expr)}, '~', chr(10)), chr(92) || '>', '>'), chr(92) || '<', '<')"
    )


def collapse(expr: str) -> str:
    return (
        "nullif(trim(regexp_replace("
        f"{blank(expr)}, chr(92) || 's+', ' ', 'g')), '')"
    )


def as_date(expr: str) -> str:
    return f"try_cast({blank(expr)} AS DATE)"


def as_int(expr: str) -> str:
    return f"try_cast({blank(expr)} AS BIGINT)"


def as_bool(expr: str) -> str:
    return (
        f"CASE lower({blank(expr)}) WHEN 't' THEN TRUE WHEN 'f' THEN FALSE ELSE NULL END"
    )


def age_years(num: str, unit: str) -> str:
    return f"""
    CASE {unit}
        WHEN 'year' THEN {num} / 1.0
        WHEN 'month' THEN {num} / 12.0
        WHEN 'week' THEN {num} / 52.1775
        WHEN 'day' THEN {num} / 365.25
        WHEN 'hour' THEN {num} / (365.25 * 24)
        WHEN 'minute' THEN {num} / (365.25 * 24 * 60)
        ELSE NULL
    END
    """


def dedup(items: str) -> str:
    return f"list_filter({items}, lambda x, i: list_position({items}, x) = i)"


def conditions_sql() -> str:
    src = "coalesce(conditions, CAST([] AS STRUCT(name VARCHAR)[]))"
    items = f"""
    list_transform({src}, lambda x: struct_pack(
        name := nullif(trim(x.name), ''),
        name_normalized := nullif(trim(regexp_replace(
            rtrim(lower(trim(x.name)), '.'), chr(92) || 's+', ' ', 'g'
        )), '')
    ))
    """
    return dedup(items)


def interventions_sql() -> str:
    src = (
        "coalesce(interventions, CAST([] AS STRUCT("
        "intervention_type VARCHAR, name VARCHAR, description VARCHAR)[]))"
    )
    items = f"""
    list_transform({src}, lambda x: struct_pack(
        intervention_type := upper(nullif(trim(x.intervention_type), '')),
        name := nullif(trim(x.name), ''),
        description := {rich("x.description")}
    ))
    """
    return dedup(items)


def sponsors_sql() -> str:
    src = (
        "coalesce(sponsors, CAST([] AS STRUCT("
        "agency_class VARCHAR, lead_or_collaborator VARCHAR, name VARCHAR)[]))"
    )
    items = f"""
    list_transform({src}, lambda x: struct_pack(
        agency_class := upper(nullif(trim(x.agency_class), '')),
        lead_or_collaborator := upper(nullif(trim(x.lead_or_collaborator), '')),
        name := {collapse("x.name")}
    ))
    """
    return dedup(items)


def countries_sql() -> str:
    src = "coalesce(countries, CAST([] AS STRUCT(name VARCHAR, removed VARCHAR)[]))"
    items = f"""
    list_transform({src}, lambda x: struct_pack(
        name := nullif(trim(x.name), ''),
        removed := CASE lower(nullif(trim(x.removed), ''))
            WHEN 't' THEN TRUE
            WHEN 'f' THEN FALSE
            ELSE NULL
        END
    ))
    """
    return dedup(items)


def mesh_sql() -> str:
    src = (
        "coalesce(mesh_terms, CAST([] AS STRUCT("
        "mesh_term VARCHAR, mesh_type VARCHAR)[]))"
    )
    items = f"""
    list_transform({src}, lambda x: struct_pack(
        mesh_term := nullif(trim(x.mesh_term), ''),
        mesh_type := nullif(trim(x.mesh_type), ''),
        mesh_term_normalized := lower(nullif(trim(x.mesh_term), ''))
    ))
    """
    return dedup(items)


def scalar_columns() -> list[tuple[str, str]]:
    columns = [("nct_id", code("nct_id"))]
    columns += [(name, as_date(name)) for name in DATE_COLS]
    columns += [(name, as_int(name)) for name in (*INT_COLS, *AGE_NUM_COLS)]
    columns += [(name, as_bool(name)) for name in BOOL_COLS]
    columns += [(name, code(name)) for name in CODE_COLS]
    columns += [(name, rich(name)) for name in RICH_COLS]
    columns += [(name, blank(name)) for name in TEXT_COLS]
    columns += [
        ("minimum_age_unit", f"lower({blank('minimum_age_unit')})"),
        ("maximum_age_unit", f"lower({blank('maximum_age_unit')})"),
        ("_ingested_at", "_ingested_at"),
    ]
    return columns


def build_estudos_sql() -> str:
    select_list = ",\n        ".join(
        f"{expr} AS {name}" for name, expr in scalar_columns()
    )
    phase_list = ", ".join(f"'{phase}'" for phase in PHASE_ORDER)
    return f"""
    CREATE OR REPLACE TABLE silver.estudos AS
    WITH typed AS (
        SELECT
            {select_list},
            {conditions_sql()} AS conditions,
            {interventions_sql()} AS interventions,
            {sponsors_sql()} AS sponsors,
            {countries_sql()} AS countries,
            {mesh_sql()} AS mesh_terms
        FROM raw.estudos
    )
    SELECT
        typed.nct_id,
        typed.brief_title,
        typed.official_title,
        typed.brief_summary,
        typed.criteria,
        typed.study_type,
        typed.overall_status,
        typed.last_known_status,
        CASE
            WHEN typed.overall_status = 'UNKNOWN' AND typed.last_known_status IS NOT NULL
                THEN typed.last_known_status
            ELSE typed.overall_status
        END AS status_efetivo,
        typed.why_stopped,
        typed.phase,
        CASE
            WHEN typed.phase IS NULL THEN CAST([] AS VARCHAR[])
            ELSE list_filter(
                [{phase_list}],
                lambda p: list_contains(string_split(typed.phase, '/'), p)
            )
        END AS phases,
        typed.start_date,
        typed.start_date_type,
        typed.completion_date,
        typed.completion_date_type,
        typed.primary_completion_date,
        typed.primary_completion_date_type,
        year(typed.primary_completion_date) AS ano_conclusao_primaria,
        typed.enrollment,
        typed.enrollment_type,
        typed.number_of_arms,
        typed.allocation,
        typed.intervention_model,
        typed.primary_purpose,
        typed.masking,
        {age_years("typed.minimum_age_num", "typed.minimum_age_unit")} AS minimum_age_years,
        {age_years("typed.maximum_age_num", "typed.maximum_age_unit")} AS maximum_age_years,
        typed.gender,
        typed.healthy_volunteers,
        typed.adult,
        typed.child,
        typed.older_adult,
        typed.conditions,
        typed.interventions,
        typed.mesh_terms,
        list_filter(typed.sponsors, lambda x: x.lead_or_collaborator = 'LEAD') AS lead_sponsors,
        list_filter(typed.countries, lambda x: x.removed IS NOT TRUE) AS countries_current,
        typed.were_results_reported,
        coalesce(regexp_full_match(typed.nct_id, '^NCT[0-9]{{8}}$'), FALSE) AS nct_id_valido,
        typed._ingested_at,
        current_timestamp AS _silver_at
    FROM typed
    """


def conversion_sql(column: str, predicate: str) -> str:
    return f"""
    SELECT upper(trim(nct_id)), 'conversao_invalida', '{column}', {blank(column)}
    FROM raw.estudos
    WHERE {predicate}
    """


def quality_statements() -> list[tuple[str, str]]:
    statements: list[tuple[str, str]] = []
    for column in DATE_COLS:
        cleaned = blank(column)
        statements.append(
            (
                f"conversao_invalida:{column}",
                conversion_sql(
                    column,
                    f"{cleaned} IS NOT NULL AND try_cast({cleaned} AS DATE) IS NULL",
                ),
            )
        )
    for column in (*INT_COLS, *AGE_NUM_COLS):
        cleaned = blank(column)
        statements.append(
            (
                f"conversao_invalida:{column}",
                conversion_sql(
                    column,
                    f"{cleaned} IS NOT NULL AND try_cast({cleaned} AS BIGINT) IS NULL",
                ),
            )
        )
    for column in BOOL_COLS:
        cleaned = blank(column)
        statements.append(
            (
                f"conversao_invalida:{column}",
                conversion_sql(
                    column,
                    f"{cleaned} IS NOT NULL AND lower({cleaned}) NOT IN ('t', 'f')",
                ),
            )
        )
    statements.append(
        (
            "conversao_invalida:countries.removed",
            """
            SELECT upper(trim(nct_id)), 'conversao_invalida', 'countries.removed',
                   nullif(trim(unnest.removed), '')
            FROM raw.estudos, unnest(countries)
            WHERE nullif(trim(unnest.removed), '') IS NOT NULL
              AND lower(trim(unnest.removed)) NOT IN ('t', 'f')
            """,
        )
    )
    phase_in = ", ".join(f"'{phase}'" for phase in PHASE_ORDER)
    units_in = ", ".join(f"'{unit}'" for unit in AGE_UNITS)
    for bound in ("minimum", "maximum"):
        unit = f"lower({blank(f'{bound}_age_unit')})"
        statements.append(
            (
                f"unidade_idade_desconhecida:{bound}",
                f"""
                SELECT upper(trim(nct_id)), 'unidade_idade_desconhecida',
                       '{bound}_age_unit', {unit}
                FROM raw.estudos
                WHERE {unit} IS NOT NULL
                  AND {unit} NOT IN ({units_in})
                """,
            )
        )
    statements.extend(
        [
            (
                "nct_id_fora_do_padrao",
                """
                SELECT nct_id, 'nct_id_fora_do_padrao', 'nct_id', nct_id
                FROM silver.estudos
                WHERE NOT nct_id_valido
                """,
            ),
            (
                "fase_fora_do_dominio",
                f"""
                SELECT nct_id, 'fase_fora_do_dominio', 'phase', nullif(trim(unnest), '')
                FROM silver.estudos, unnest(string_split(phase, '/'))
                WHERE nullif(trim(unnest), '') IS NOT NULL
                  AND nullif(trim(unnest), '') NOT IN ({phase_in})
                """,
            ),
            (
                "conclusao_anterior_ao_inicio",
                """
                SELECT nct_id, 'conclusao_anterior_ao_inicio', 'completion_date',
                       cast(completion_date AS VARCHAR)
                FROM silver.estudos
                WHERE completion_date < start_date
                """,
            ),
            (
                "conclusao_primaria_posterior_a_conclusao",
                """
                SELECT nct_id, 'conclusao_primaria_posterior_a_conclusao',
                       'primary_completion_date', cast(primary_completion_date AS VARCHAR)
                FROM silver.estudos
                WHERE primary_completion_date > completion_date
                """,
            ),
            (
                "enrollment_negativo",
                """
                SELECT nct_id, 'enrollment_negativo', 'enrollment', cast(enrollment AS VARCHAR)
                FROM silver.estudos
                WHERE enrollment < 0
                """,
            ),
            (
                "enrollment_acima_de_10_milhoes",
                """
                SELECT nct_id, 'enrollment_acima_de_10_milhoes', 'enrollment',
                       cast(enrollment AS VARCHAR)
                FROM silver.estudos
                WHERE enrollment > 10000000
                """,
            ),
            (
                "enrollment_zero_concluido",
                """
                SELECT nct_id, 'enrollment_zero_concluido', 'enrollment', '0'
                FROM silver.estudos
                WHERE enrollment = 0 AND overall_status = 'COMPLETED'
                """,
            ),
            (
                "numero_bracos_negativo",
                """
                SELECT nct_id, 'numero_bracos_negativo', 'number_of_arms',
                       cast(number_of_arms AS VARCHAR)
                FROM silver.estudos
                WHERE number_of_arms < 0
                """,
            ),
            (
                "idade_minima_maior_que_maxima",
                """
                SELECT nct_id, 'idade_minima_maior_que_maxima', 'minimum_age_years',
                       cast(minimum_age_years AS VARCHAR)
                FROM silver.estudos
                WHERE minimum_age_years > maximum_age_years
                """,
            ),
            (
                "idade_maxima_crianca_com_older_adult",
                """
                SELECT nct_id, 'idade_maxima_crianca_com_older_adult', 'older_adult',
                       cast(maximum_age_years AS VARCHAR)
                FROM silver.estudos
                WHERE maximum_age_years < 18 AND older_adult
                """,
            ),
            (
                "idade_minima_idoso_com_child",
                """
                SELECT nct_id, 'idade_minima_idoso_com_child', 'child',
                       cast(minimum_age_years AS VARCHAR)
                FROM silver.estudos
                WHERE minimum_age_years >= 65 AND child
                """,
            ),
            (
                "multiplos_patrocinadores_lead",
                """
                SELECT nct_id, 'multiplos_patrocinadores_lead', 'lead_sponsors',
                       cast(len(lead_sponsors) AS VARCHAR)
                FROM silver.estudos
                WHERE len(lead_sponsors) > 1
                """,
            ),
            (
                "intervencional_sem_fase",
                """
                SELECT nct_id, 'intervencional_sem_fase', 'phase', NULL
                FROM silver.estudos
                WHERE study_type = 'INTERVENTIONAL' AND phase IS NULL
                """,
            ),
            (
                "encerrado_sem_motivo",
                """
                SELECT nct_id, 'encerrado_sem_motivo', 'why_stopped', overall_status
                FROM silver.estudos
                WHERE overall_status IN ('TERMINATED', 'WITHDRAWN')
                  AND why_stopped IS NULL
                """,
            ),
        ]
    )
    for column in DATE_COLS:
        statements.append(
            (
                f"ano_fora_do_intervalo:{column}",
                f"""
                SELECT nct_id, 'ano_fora_do_intervalo', '{column}', cast({column} AS VARCHAR)
                FROM silver.estudos
                WHERE {column} IS NOT NULL
                  AND (year({column}) < 1900 OR year({column}) > 2100)
                """,
            )
        )
    for column, type_column in DATE_TYPE_PAIRS:
        statements.append(
            (
                f"data_actual_no_futuro:{column}",
                f"""
                SELECT nct_id, 'data_actual_no_futuro', '{column}', cast({column} AS VARCHAR)
                FROM silver.estudos
                WHERE {type_column} = 'ACTUAL'
                  AND {column} > cast(_silver_at AS DATE)
                """,
            )
        )
        statements.append(
            (
                f"data_sem_tipo:{column}",
                f"""
                SELECT nct_id, 'data_sem_tipo', '{column}', cast({column} AS VARCHAR)
                FROM silver.estudos
                WHERE {column} IS NOT NULL AND {type_column} IS NULL
                """,
            )
        )
        statements.append(
            (
                f"tipo_sem_data:{type_column}",
                f"""
                SELECT nct_id, 'tipo_sem_data', '{type_column}', {type_column}
                FROM silver.estudos
                WHERE {column} IS NULL AND {type_column} IS NOT NULL
                """,
            )
        )
    return statements


def connect() -> duckdb.DuckDBPyConnection:
    if not DB_PATH.is_file():
        raise FileNotFoundError(DB_PATH)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute("SET preserve_insertion_order=false")
    con.execute("SET threads=2")
    con.execute(f"SET temp_directory='{TEMP_DIR.as_posix()}'")
    return con


def compact_database() -> None:
    compact_path = DB_PATH.with_name("clinical_trials.compact.duckdb")
    for path in (compact_path, Path(str(compact_path) + ".wal")):
        if path.exists():
            path.unlink()
    source = DB_PATH.as_posix().replace("'", "''")
    target = compact_path.as_posix().replace("'", "''")
    con = duckdb.connect()
    try:
        con.execute(f"ATTACH '{source}' AS src (READ_ONLY)")
        con.execute(f"ATTACH '{target}' AS dst")
        con.execute("COPY FROM DATABASE src TO dst")
    finally:
        con.close()
    DB_PATH.unlink()
    wal = Path(str(DB_PATH) + ".wal")
    if wal.exists():
        wal.unlink()
    compact_path.replace(DB_PATH)


def main() -> None:
    con = connect()
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS silver")
        print("gravando silver.estudos...", flush=True)
        con.execute(build_estudos_sql())
        raw_n, raw_d = con.execute(
            "SELECT count(*), count(DISTINCT nct_id) FROM raw.estudos"
        ).fetchone()
        loaded, distinct = con.execute(
            "SELECT count(*), count(DISTINCT nct_id) FROM silver.estudos"
        ).fetchone()
        columns = len(con.execute("SELECT * FROM silver.estudos LIMIT 0").description)
        print(f"raw.estudos: {raw_n}")
        print(f"silver.estudos: {loaded} linhas, {columns} colunas")
        print(f"nct_id distintos: {distinct}")
        if loaded != raw_n or distinct != raw_n:
            print(
                "Falha: silver.estudos não tem uma linha por estudo da raw.",
                file=sys.stderr,
            )
            sys.exit(1)

        con.execute("DROP TABLE IF EXISTS silver.qualidade")
        con.execute(
            """
            CREATE TABLE silver.qualidade (
                nct_id VARCHAR,
                regra VARCHAR,
                coluna VARCHAR,
                valor VARCHAR
            )
            """
        )
        for name, sql in quality_statements():
            print(f"alerta {name}...", flush=True)
            con.execute(f"INSERT INTO silver.qualidade {sql}")
        totals = con.execute(
            """
            SELECT regra, count(*) AS total
            FROM silver.qualidade
            GROUP BY regra
            ORDER BY total DESC, regra
            """
        ).fetchall()
        alertas = sum(total for _, total in totals)
        print(f"alertas: {alertas}")
        for regra, total in totals:
            print(f"{regra}: {total}")
    finally:
        con.close()

    print("compactando banco...", flush=True)
    compact_database()
    print(f"banco: {DB_PATH}")


if __name__ == "__main__":
    main()
