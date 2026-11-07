"""Copia gold.estudos e gold.referencias para o MySQL da IA do professor."""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pymysql

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"
SCHEMA_PATH = ROOT / "sql" / "schema_mysql.sql"
ENV_VARS = (
    "MYSQL_HOST",
    "MYSQL_PORT",
    "MYSQL_USER",
    "MYSQL_PASSWORD",
    "MYSQL_DATABASE",
)
GROUPS = ("pilates", "fisioterapia", "mobilidade", "forca")
EXAMPLE_CALL = (
    "low back pain",
    "pilates,fisioterapia,mobilidade,forca",
    45,
    5,
)
TEXT_LIMIT = 65000

# (coluna, tamanho máximo do texto no MySQL ou None)
TABLES: dict[str, tuple[tuple[str, int | None], ...]] = {
    "estudo": (
        ("nct_id", 20),
        ("brief_title", None),
        ("brief_summary", None),
        ("study_type", 64),
        ("completion_date", None),
        ("enrollment", None),
        ("enrollment_type", 32),
        ("randomizado", None),
        ("minimum_age_years", None),
        ("maximum_age_years", None),
        ("gender", 32),
        ("qtd_artigos_pubmed", None),
        ("url", 255),
        ("texto_busca", TEXT_LIMIT),
        ("gold_at", None),
    ),
    "estudo_grupo": (
        ("nct_id", 20),
        ("grupo", 32),
    ),
    "referencia": (
        ("nct_id", 20),
        ("pmid", 16),
        ("reference_type", 32),
        ("prioridade", None),
        ("titulo", None),
        ("periodico", 512),
        ("ano", None),
        ("resumo", None),
        ("tipos_publicacao", 1024),
        ("doi", 255),
        ("link_pubmed", 64),
        ("busca_status", 16),
    ),
}
BATCH = {"estudo": 500, "estudo_grupo": 1000, "referencia": 200}


def require_env() -> dict[str, str]:
    missing = [name for name in ENV_VARS if not os.environ.get(name)]
    if missing:
        print(
            f"Falta variável de ambiente: {', '.join(missing)}",
            file=sys.stderr,
        )
        sys.exit(1)
    port = os.environ["MYSQL_PORT"]
    if not port.isdigit():
        print("MYSQL_PORT precisa ser um número.", file=sys.stderr)
        sys.exit(1)
    return {
        "host": os.environ["MYSQL_HOST"],
        "port": port,
        "user": os.environ["MYSQL_USER"],
        "password": os.environ["MYSQL_PASSWORD"],
        "database": os.environ["MYSQL_DATABASE"],
    }


def without_comments(statement: str) -> str:
    lines = [
        line for line in statement.splitlines() if not line.strip().startswith("--")
    ]
    return "\n".join(lines).strip()


def sql_statements(script: str) -> list[str]:
    delimiter = ";"
    pending: list[str] = []
    statements: list[str] = []

    def flush() -> None:
        statement = without_comments("\n".join(pending))
        pending.clear()
        if statement.endswith(delimiter):
            statement = statement[: -len(delimiter)].strip()
        if statement:
            statements.append(statement)

    for line in script.splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("DELIMITER "):
            if any(part.strip() for part in pending):
                flush()
            else:
                pending.clear()
            delimiter = stripped.split(None, 1)[1]
            continue
        pending.append(line)
        if "\n".join(pending).rstrip().endswith(delimiter):
            flush()
    if any(part.strip() for part in pending):
        flush()
    return statements


def split_schema(script: str) -> tuple[dict[str, str], list[str]]:
    tables: dict[str, str] = {}
    others: list[str] = []
    pattern = re.compile(r"^CREATE TABLE IF NOT EXISTS (\w+)\s*\(", re.IGNORECASE)
    for statement in sql_statements(script):
        match = pattern.match(statement)
        if match:
            tables[match.group(1)] = statement
        else:
            others.append(statement)
    unknown = set(tables) ^ set(TABLES)
    if unknown:
        raise SystemExit(
            "schema_mysql.sql e load_mysql.py divergem nas tabelas: "
            + ", ".join(sorted(unknown))
        )
    return tables, others


def staging_ddl(name: str, statement: str) -> str:
    return re.sub(
        rf"^CREATE TABLE IF NOT EXISTS {name}\s*\(",
        f"CREATE TABLE {name}_novo (",
        statement,
        count=1,
        flags=re.IGNORECASE,
    )


def fold(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(text.lower().split())


def plain(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    if isinstance(value, bool):
        return int(value)
    return value


def clip(value: Any, size: int | None) -> Any:
    value = plain(value)
    if size is not None and isinstance(value, str) and len(value) > size:
        return value[:size]
    return value


def as_rows(table: str, records: list[dict[str, Any]]) -> list[tuple]:
    columns = TABLES[table]
    return [
        tuple(clip(record.get(name), size) for name, size in columns)
        for record in records
    ]


def texto_busca(parts: list[str | None]) -> str:
    pieces: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        token = fold(raw)
        if token and token not in seen:
            seen.add(token)
            pieces.append(token)
    return " ".join(pieces)


def fetch_dicts(duck: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cursor = duck.execute(sql)
    names = [item[0] for item in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def load_gold(duck: duckdb.DuckDBPyConnection) -> dict[str, list[tuple]]:
    estudos = fetch_dicts(
        duck,
        """
        SELECT
            nct_id,
            brief_title,
            brief_summary,
            study_type,
            completion_date,
            enrollment,
            enrollment_type,
            randomizado,
            minimum_age_years,
            maximum_age_years,
            gender,
            qtd_artigos_pubmed,
            url,
            CAST(_gold_at AS TIMESTAMP) AS gold_at,
            list_transform(conditions, x -> x.name) AS condicoes,
            list_transform(conditions, x -> x.name_normalized) AS condicoes_norm,
            list_transform(interventions, x -> x.name) AS intervencoes,
            mesh_terms,
            grupos
        FROM gold.estudos
        ORDER BY nct_id
        """,
    )
    referencias = fetch_dicts(
        duck,
        """
        SELECT
            nct_id,
            pmid,
            reference_type,
            prioridade,
            titulo,
            periodico,
            ano,
            resumo,
            array_to_string(tipos_publicacao, '; ') AS tipos_publicacao,
            doi,
            link_pubmed,
            busca_status
        FROM gold.referencias
        ORDER BY nct_id, prioridade, pmid
        """,
    )
    article_titles: dict[str, list[str]] = {}
    for ref in referencias:
        if ref["titulo"]:
            article_titles.setdefault(ref["nct_id"], []).append(ref["titulo"])
    grupos: list[dict[str, Any]] = []
    for estudo in estudos:
        estudo["texto_busca"] = texto_busca(
            [
                estudo["brief_title"],
                *(estudo["condicoes"] or []),
                *(estudo["condicoes_norm"] or []),
                *(estudo["mesh_terms"] or []),
                *(estudo["intervencoes"] or []),
                *article_titles.get(estudo["nct_id"], []),
            ]
        )
        for grupo in dict.fromkeys(estudo["grupos"] or []):
            grupos.append({"nct_id": estudo["nct_id"], "grupo": grupo})
    return {
        "estudo": as_rows("estudo", estudos),
        "estudo_grupo": as_rows("estudo_grupo", grupos),
        "referencia": as_rows("referencia", referencias),
    }


def insert_sql(table: str) -> str:
    columns = [name for name, _size in TABLES[table]]
    marks = ", ".join(["%s"] * len(columns))
    return f"INSERT INTO {table}_novo ({', '.join(columns)}) VALUES ({marks})"


def insert_rows(cur: pymysql.cursors.Cursor, table: str, rows: list[tuple]) -> None:
    sql = insert_sql(table)
    size = BATCH[table]
    for start in range(0, len(rows), size):
        cur.executemany(sql, rows[start : start + size])


def scalar(cur: pymysql.cursors.Cursor, sql: str) -> int:
    cur.execute(sql)
    return cur.fetchone()[0]


def validate_staging(
    cur: pymysql.cursors.Cursor,
    tables: dict[str, list[tuple]],
) -> list[str]:
    expected_groups = {grupo: 0 for grupo in GROUPS}
    group_index = [name for name, _size in TABLES["estudo_grupo"]].index("grupo")
    for row in tables["estudo_grupo"]:
        expected_groups[row[group_index]] = expected_groups.get(row[group_index], 0) + 1
    mismatches: list[str] = []
    for table, rows in tables.items():
        total = scalar(cur, f"SELECT COUNT(*) FROM {table}_novo")
        print(f"{table}: {total}")
        if total != len(rows):
            mismatches.append(f"{table} {total} em vez de {len(rows)}")
    cur.execute("SELECT grupo, COUNT(*) FROM estudo_grupo_novo GROUP BY grupo")
    found = dict(cur.fetchall())
    for grupo in sorted(set(found) | set(expected_groups)):
        actual = found.get(grupo, 0)
        expected = expected_groups.get(grupo, 0)
        print(f"{grupo}: {actual}")
        if grupo not in GROUPS:
            mismatches.append(f"grupo fora da gold: {grupo}")
        elif actual != expected:
            mismatches.append(f"{grupo} {actual} em vez de {expected}")
    without_group = scalar(
        cur,
        """
        SELECT COUNT(*)
        FROM estudo_novo AS e
        WHERE NOT EXISTS (
            SELECT 1 FROM estudo_grupo_novo AS g WHERE g.nct_id = e.nct_id
        )
        """,
    )
    if without_group:
        mismatches.append(f"{without_group} estudos sem um dos quatro grupos")
    for child in ("estudo_grupo", "referencia"):
        orphans = scalar(
            cur,
            f"""
            SELECT COUNT(*)
            FROM {child}_novo AS c
            WHERE NOT EXISTS (
                SELECT 1 FROM estudo_novo AS e WHERE e.nct_id = c.nct_id
            )
            """,
        )
        if orphans:
            mismatches.append(f"{orphans} linhas de {child} sem estudo")
    return mismatches


def existing_tables(cur: pymysql.cursors.Cursor, database: str) -> set[str]:
    cur.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
        (database,),
    )
    return {row[0] for row in cur.fetchall()}


def drop_tables(cur: pymysql.cursors.Cursor, names: list[str]) -> None:
    if not names:
        return
    cur.execute("SET FOREIGN_KEY_CHECKS = 0")
    try:
        for name in names:
            cur.execute(f"DROP TABLE IF EXISTS {name}")
    finally:
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")


def swap_tables(cur: pymysql.cursors.Cursor, database: str) -> None:
    drop_tables(cur, [f"{name}_antigo" for name in TABLES])
    current = existing_tables(cur, database)
    renames = [f"{name} TO {name}_antigo" for name in TABLES if name in current]
    renames += [f"{name}_novo TO {name}" for name in TABLES]
    cur.execute("RENAME TABLE " + ", ".join(renames))
    drop_tables(cur, [f"{name}_antigo" for name in TABLES])


def grant_app_user(cur: pymysql.cursors.Cursor, database: str) -> None:
    user = os.environ.get("MYSQL_APP_USER")
    if not user:
        print(
            "MYSQL_APP_USER não definido. Se a aplicação usa uma conta só com "
            "EXECUTE, refaça o GRANT: o DROP PROCEDURE remove essa permissão.",
            flush=True,
        )
        return
    host = os.environ.get("MYSQL_APP_HOST", "%")
    cur.execute(
        f"GRANT EXECUTE ON PROCEDURE `{database}`.`buscar_estudos_para_aula` TO %s@%s",
        (user, host),
    )
    print(f"EXECUTE concedido a {user}@{host}", flush=True)


def smoke_test(cur: pymysql.cursors.Cursor) -> None:
    cur.execute(
        "CALL buscar_estudos_para_aula(%s, %s, %s, %s)",
        EXAMPLE_CALL,
    )
    rows = cur.fetchall()
    columns = [item[0] for item in (cur.description or [])]
    while cur.nextset():
        extra = cur.fetchall()
        if extra:
            rows = extra
            columns = [item[0] for item in cur.description or []]
    print(
        "buscar_estudos_para_aula"
        f"({EXAMPLE_CALL[0]!r}, {EXAMPLE_CALL[1]!r}, {EXAMPLE_CALL[2]}, {EXAMPLE_CALL[3]})"
        f": {len(rows)} fichas"
    )
    for row in rows:
        card = dict(zip(columns, row))
        resumo = " ".join(str(card.get("resumo") or "").split())
        if len(resumo) > 180:
            resumo = resumo[:180] + "..."
        titulo = card.get("titulo_artigo") or card.get("titulo_estudo")
        print(f"{titulo} | {card.get('tipo_referencia')} | {card.get('link')} | {resumo}")


def main() -> None:
    if not DB_PATH.is_file():
        raise FileNotFoundError(DB_PATH)
    if not SCHEMA_PATH.is_file():
        raise FileNotFoundError(SCHEMA_PATH)
    settings = require_env()
    table_ddl, other_statements = split_schema(SCHEMA_PATH.read_text(encoding="utf-8"))
    print("lendo gold...", flush=True)
    duck = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        tables = load_gold(duck)
    finally:
        duck.close()
    print(
        f"gold lida: {len(tables['estudo'])} estudos, "
        f"{len(tables['referencia'])} referencias",
        flush=True,
    )
    try:
        mysql = pymysql.connect(
            host=settings["host"],
            port=int(settings["port"]),
            user=settings["user"],
            password=settings["password"],
            database=settings["database"],
            charset="utf8mb4",
            autocommit=False,
        )
    except pymysql.err.OperationalError as exc:
        if exc.args and exc.args[0] == 1049:
            print(
                f"Crie o banco {settings['database']} no MySQL antes de rodar a carga.",
                file=sys.stderr,
            )
            sys.exit(1)
        raise
    try:
        with mysql.cursor() as cur:
            print("criando tabelas _novo...", flush=True)
            drop_tables(cur, [f"{name}_novo" for name in TABLES])
            for name in TABLES:
                cur.execute(staging_ddl(name, table_ddl[name]))
            for name in TABLES:
                print(f"gravando {name}_novo...", flush=True)
                insert_rows(cur, name, tables[name])
            mysql.commit()
            print("conferindo carga...", flush=True)
            mismatches = validate_staging(cur, tables)
            if mismatches:
                drop_tables(cur, [f"{name}_novo" for name in TABLES])
                print(
                    "Falha na carga, tabelas em uso mantidas: " + "; ".join(mismatches),
                    file=sys.stderr,
                )
                sys.exit(1)
            print("trocando tabelas...", flush=True)
            swap_tables(cur, settings["database"])
            print("aplicando procedure e limpeza do schema...", flush=True)
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            try:
                for statement in other_statements:
                    cur.execute(statement)
            finally:
                cur.execute("SET FOREIGN_KEY_CHECKS = 1")
            grant_app_user(cur, settings["database"])
            mysql.commit()
            smoke_test(cur)
    finally:
        mysql.close()
    print(f"banco mysql: {settings['database']} em {settings['host']}")


if __name__ == "__main__":
    main()
