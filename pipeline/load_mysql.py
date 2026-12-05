"""Copia gold.estudos e gold.referencias para as tabelas etl_ do banco oficial."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pymysql

from settings import (
    ConfigError,
    MySQLConfig,
    describe_error,
    env,
    load_env,
    mysql_config,
    mysql_connection,
    tls_in_use,
)

load_env()

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"
SNAPSHOT_PATH = ROOT / "data" / "snapshot.txt"
SCHEMA_PATH = ROOT / "sql" / "schema_mysql.sql"
PREFIX = "etl_"
CONTROL_TABLE = "etl_carga"
PROCEDURE = "buscar_estudos_para_aula"
TEST_TABLE = "etl_teste"
TEST_PROCEDURE = "etl_teste_procedure"
GROUPS = ("pilates", "fisioterapia", "mobilidade", "forca")
EXAMPLE_CALL = (
    "low back pain",
    "pilates,fisioterapia,mobilidade,forca",
    45,
    5,
)
TEXT_LIMIT = 65000
MAX_STATEMENT_BYTES = 8 * 1024 * 1024

# (coluna, tamanho máximo do texto no MySQL ou None)
TABLES: dict[str, tuple[tuple[str, int | None], ...]] = {
    "etl_estudo": (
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
    "etl_estudo_grupo": (
        ("nct_id", 20),
        ("grupo", 32),
    ),
    "etl_referencia": (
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

OUTSIDE_PREFIX = [
    name for name in (*TABLES, CONTROL_TABLE, TEST_TABLE) if not name.startswith(PREFIX)
]
if OUTSIDE_PREFIX:
    raise SystemExit(f"Tabelas sem o prefixo {PREFIX}: {', '.join(OUTSIDE_PREFIX)}")

INDEX_LINE = re.compile(
    r"^\s*((?:FULLTEXT\s+|UNIQUE\s+)?KEY\s+\w+\s*\(.+\))\s*,?\s*$",
    re.IGNORECASE,
)


@contextmanager
def stage(label: str) -> Iterator[None]:
    print(f"{label}...", flush=True)
    start = time.perf_counter()
    yield
    print(f"  {label}: {time.perf_counter() - start:.1f}s", flush=True)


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


def split_schema(script: str) -> tuple[dict[str, str], str, list[str]]:
    tables: dict[str, str] = {}
    control = ""
    others: list[str] = []
    pattern = re.compile(r"^CREATE TABLE IF NOT EXISTS (\w+)\s*\(", re.IGNORECASE)
    for statement in sql_statements(script):
        match = pattern.match(statement)
        if not match:
            others.append(statement)
        elif match.group(1) == CONTROL_TABLE:
            control = statement
        else:
            tables[match.group(1)] = statement
    unknown = set(tables) ^ set(TABLES)
    if unknown or not control:
        raise SystemExit(
            "schema_mysql.sql e load_mysql.py divergem nas tabelas: "
            + ", ".join(sorted(unknown) or [CONTROL_TABLE])
        )
    return tables, control, others


def staging_ddl(name: str, statement: str) -> tuple[str, list[str]]:
    create = re.sub(
        rf"^CREATE TABLE IF NOT EXISTS {name}\s*\(",
        f"CREATE TABLE {name}_novo (",
        statement,
        count=1,
        flags=re.IGNORECASE,
    )
    kept: list[str] = []
    indexes: list[str] = []
    for line in create.splitlines():
        match = INDEX_LINE.match(line)
        if match:
            indexes.append(match.group(1).strip())
        else:
            kept.append(line)
    closing = max(i for i, line in enumerate(kept) if line.lstrip().startswith(")"))
    kept[closing - 1] = kept[closing - 1].rstrip().rstrip(",")
    return "\n".join(kept), indexes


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
            list_transform(conditions, lambda x: x.name) AS condicoes,
            list_transform(conditions, lambda x: x.name_normalized) AS condicoes_norm,
            list_transform(interventions, lambda x: x.name) AS intervencoes,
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
        ORDER BY nct_id, pmid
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
        for grupo in sorted(set(estudo["grupos"] or [])):
            grupos.append({"nct_id": estudo["nct_id"], "grupo": grupo})
    return {
        "etl_estudo": as_rows("etl_estudo", estudos),
        "etl_estudo_grupo": as_rows("etl_estudo_grupo", grupos),
        "etl_referencia": as_rows("etl_referencia", referencias),
    }


def fingerprint(tables: dict[str, list[tuple]], schema: str) -> str:
    digest = hashlib.sha256(schema.encode("utf-8"))
    for name in TABLES:
        digest.update(name.encode("utf-8"))
        for row in tables[name]:
            digest.update(repr(row).encode("utf-8"))
    return digest.hexdigest()


def insert_sql(table: str) -> str:
    columns = [name for name, _size in TABLES[table]]
    marks = ", ".join(["%s"] * len(columns))
    return f"INSERT INTO {table}_novo ({', '.join(columns)}) VALUES ({marks})"


def statement_limit(cur: pymysql.cursors.Cursor) -> int:
    packet = scalar(cur, "SELECT @@max_allowed_packet")
    return max(1024 * 1024, min(packet // 2, MAX_STATEMENT_BYTES))


def insert_rows(
    cur: pymysql.cursors.Cursor,
    table: str,
    rows: list[tuple],
    limit: int,
) -> None:
    cur.max_stmt_length = limit
    cur.executemany(insert_sql(table), rows)


def scalar(cur: pymysql.cursors.Cursor, sql: str, args: Any = None) -> Any:
    cur.execute(sql, args)
    row = cur.fetchone()
    return row[0] if row else None


def validate_staging(
    cur: pymysql.cursors.Cursor,
    tables: dict[str, list[tuple]],
) -> list[str]:
    expected_groups = {grupo: 0 for grupo in GROUPS}
    group_index = [name for name, _size in TABLES["etl_estudo_grupo"]].index("grupo")
    for row in tables["etl_estudo_grupo"]:
        expected_groups[row[group_index]] = expected_groups.get(row[group_index], 0) + 1
    mismatches: list[str] = []
    for table, rows in tables.items():
        total = scalar(cur, f"SELECT COUNT(*) FROM {table}_novo")
        print(f"{table}: {total}")
        if total != len(rows):
            mismatches.append(f"{table} {total} em vez de {len(rows)}")
    cur.execute("SELECT grupo, COUNT(*) FROM etl_estudo_grupo_novo GROUP BY grupo")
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
        FROM etl_estudo_novo AS e
        WHERE NOT EXISTS (
            SELECT 1 FROM etl_estudo_grupo_novo AS g WHERE g.nct_id = e.nct_id
        )
        """,
    )
    if without_group:
        mismatches.append(f"{without_group} estudos sem um dos quatro grupos")
    for child in ("etl_estudo_grupo", "etl_referencia"):
        orphans = scalar(
            cur,
            f"""
            SELECT COUNT(*)
            FROM {child}_novo AS c
            WHERE NOT EXISTS (
                SELECT 1 FROM etl_estudo_novo AS e WHERE e.nct_id = c.nct_id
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
    for name in names:
        if not name.startswith(PREFIX):
            raise SystemExit(f"Recusei apagar {name}: não começa com {PREFIX}")
        cur.execute(f"DROP TABLE IF EXISTS {name}")


def swap_tables(cur: pymysql.cursors.Cursor, database: str) -> None:
    drop_tables(cur, [f"{name}_antigo" for name in TABLES])
    current = existing_tables(cur, database)
    renames = [f"{name} TO {name}_antigo" for name in TABLES if name in current]
    renames += [f"{name}_novo TO {name}" for name in TABLES]
    cur.execute("RENAME TABLE " + ", ".join(renames))
    drop_tables(cur, [f"{name}_antigo" for name in TABLES])


def procedure_exists(cur: pymysql.cursors.Cursor, database: str) -> bool:
    return bool(
        scalar(
            cur,
            """
            SELECT COUNT(*) FROM information_schema.routines
            WHERE routine_schema = %s AND routine_name = %s
            """,
            (database, PROCEDURE),
        )
    )


def last_load(
    cur: pymysql.cursors.Cursor,
    database: str,
) -> tuple[str, datetime] | None:
    if set(TABLES) - existing_tables(cur, database) or not procedure_exists(cur, database):
        return None
    cur.execute(
        f"SELECT impressao_digital, carregado_em FROM {CONTROL_TABLE} ORDER BY id DESC LIMIT 1"
    )
    row = cur.fetchone()
    return (row[0], row[1]) if row else None


def record_load(
    cur: pymysql.cursors.Cursor,
    tables: dict[str, list[tuple]],
    digest: str,
    seconds: float,
) -> None:
    gold_at_index = [name for name, _size in TABLES["etl_estudo"]].index("gold_at")
    gold_at = max((row[gold_at_index] for row in tables["etl_estudo"]), default=None)
    snapshot = SNAPSHOT_PATH.read_text(encoding="utf-8").strip() if SNAPSHOT_PATH.is_file() else None
    cur.execute(
        f"""
        INSERT INTO {CONTROL_TABLE}
            (snapshot, gold_at, impressao_digital, estudos, grupos, referencias, segundos)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            snapshot,
            gold_at,
            digest,
            len(tables["etl_estudo"]),
            len(tables["etl_estudo_grupo"]),
            len(tables["etl_referencia"]),
            round(seconds, 1),
        ),
    )


def grant_command(database: str, user: str, host: str) -> str:
    return f"GRANT EXECUTE ON PROCEDURE `{database}`.`{PROCEDURE}` TO '{user}'@'{host}';"


def grant_app_user(cur: pymysql.cursors.Cursor, database: str) -> None:
    user = env("MYSQL_APP_USER")
    if not user:
        print(
            "MYSQL_APP_USER vazio: nenhum GRANT feito. Se a conta da aplicação tem só "
            "EXECUTE na procedure, preencha MYSQL_APP_USER, porque recriar a procedure "
            "remove essa permissão. Se ela tem permissão no banco inteiro, não precisa.",
            flush=True,
        )
        return
    host = env("MYSQL_APP_HOST", "%")
    try:
        cur.execute(
            f"GRANT EXECUTE ON PROCEDURE `{database}`.`{PROCEDURE}` TO %s@%s",
            (user, host),
        )
    except pymysql.err.MySQLError as exc:
        print(
            f"AVISO: a conta de carga não conseguiu dar EXECUTE a {user}@{host} ({exc.args[-1]}). "
            "Peça ao administrador para dar GRANT OPTION à conta de carga ou para rodar, "
            f"depois de cada carga:\n  {grant_command(database, user, host)}\n"
            f"Outra saída é dar EXECUTE no banco inteiro, que não se perde na carga:\n"
            f"  GRANT EXECUTE ON `{database}`.* TO '{user}'@'{host}';",
            flush=True,
        )
        return
    print(f"EXECUTE concedido a {user}@{host}", flush=True)


def smoke_test(cur: pymysql.cursors.Cursor) -> None:
    cur.execute(f"CALL {PROCEDURE}(%s, %s, %s, %s)", EXAMPLE_CALL)
    rows = cur.fetchall()
    columns = [item[0] for item in (cur.description or [])]
    while cur.nextset():
        extra = cur.fetchall()
        if extra:
            rows = extra
            columns = [item[0] for item in cur.description or []]
    print(
        f"{PROCEDURE}"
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


def check_access(conn: pymysql.connections.Connection, config: MySQLConfig) -> list[str]:
    checks = (
        (
            "criar tabela",
            f"CREATE TABLE {TEST_TABLE} (id INT NOT NULL PRIMARY KEY, texto TEXT) "
            "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci",
        ),
        ("inserir linhas", f"INSERT INTO {TEST_TABLE} (id, texto) VALUES (1, 'teste')"),
        ("ler linhas", f"SELECT COUNT(*) FROM {TEST_TABLE}"),
        ("criar índice FULLTEXT", f"ALTER TABLE {TEST_TABLE} ADD FULLTEXT KEY ft_teste (texto)"),
        ("renomear tabela", f"RENAME TABLE {TEST_TABLE} TO {TEST_TABLE}_b"),
        ("apagar tabela", f"DROP TABLE {TEST_TABLE}_b"),
        ("criar procedure", f"CREATE PROCEDURE {TEST_PROCEDURE}() READS SQL DATA SELECT 1"),
        ("apagar procedure", f"DROP PROCEDURE {TEST_PROCEDURE}"),
    )
    cleanup = (
        f"DROP TABLE IF EXISTS {TEST_TABLE}",
        f"DROP TABLE IF EXISTS {TEST_TABLE}_b",
        f"DROP PROCEDURE IF EXISTS {TEST_PROCEDURE}",
    )
    problems: list[str] = []
    with conn.cursor() as cur:
        for statement in cleanup:
            try:
                cur.execute(statement)
            except pymysql.err.MySQLError:
                pass
        for label, statement in checks:
            try:
                cur.execute(statement)
                cur.fetchall()
            except pymysql.err.MySQLError as exc:
                problems.append(f"{label}: {exc.args[-1]}")
                break
        conn.commit()
        for statement in cleanup:
            try:
                cur.execute(statement)
            except pymysql.err.MySQLError:
                pass
        if env("MYSQL_APP_USER"):
            cur.execute("SHOW GRANTS FOR CURRENT_USER()")
            grants = " ".join(row[0] for row in cur.fetchall()).upper()
            if "GRANT OPTION" not in grants:
                print(
                    f"AVISO: {config.user} não tem GRANT OPTION. A carga vai rodar, mas não "
                    f"vai conseguir devolver o EXECUTE a {env('MYSQL_APP_USER')}.",
                    flush=True,
                )
    return problems


def run_check(config: MySQLConfig) -> None:
    with mysql_connection(config) as conn:
        cipher = tls_in_use(conn)
        print(
            f"conectado a {config.target}" + (f" com TLS ({cipher})" if cipher else " sem TLS"),
            flush=True,
        )
        problems = check_access(conn, config)
    if problems:
        raise ConfigError(
            f"A conta {config.user} conectou, mas não tem permissão para {problems[0]}. "
            "Rode o GRANT da conta de carga descrito no README."
        )
    print("conta de carga com as permissões necessárias", flush=True)


def run_load(config: MySQLConfig, force: bool) -> None:
    if not DB_PATH.is_file():
        raise FileNotFoundError(DB_PATH)
    started = time.perf_counter()
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    table_ddl, control_ddl, other_statements = split_schema(schema)
    with stage("lendo gold"):
        duck = duckdb.connect(str(DB_PATH), read_only=True)
        try:
            tables = load_gold(duck)
        finally:
            duck.close()
        digest = fingerprint(tables, schema)
    print(
        f"gold lida: {len(tables['etl_estudo'])} estudos, "
        f"{len(tables['etl_referencia'])} referencias",
        flush=True,
    )
    with mysql_connection(config) as conn, conn.cursor() as cur:
        print(f"conectado a {config.target}", flush=True)
        cur.execute(control_ddl)
        conn.commit()
        previous = last_load(cur, config.database)
        if previous and previous[0] == digest and not force:
            print(
                f"gold igual à carga de {previous[1]:%d/%m/%Y %H:%M}. Carga pulada. "
                "Use --forcar-carga para recarregar mesmo assim.",
                flush=True,
            )
            return
        limit = statement_limit(cur)
        indexes: dict[str, list[str]] = {}
        drop_tables(cur, [f"{name}_novo" for name in TABLES])
        for name in TABLES:
            create, indexes[name] = staging_ddl(name, table_ddl[name])
            cur.execute(create)
        for name in TABLES:
            with stage(f"gravando {name}_novo ({len(tables[name])} linhas)"):
                insert_rows(cur, name, tables[name], limit)
        conn.commit()
        for name in TABLES:
            if indexes[name]:
                with stage(f"índices de {name}_novo"):
                    cur.execute(
                        f"ALTER TABLE {name}_novo "
                        + ", ".join(f"ADD {index}" for index in indexes[name])
                    )
        print("conferindo carga...", flush=True)
        mismatches = validate_staging(cur, tables)
        if mismatches:
            drop_tables(cur, [f"{name}_novo" for name in TABLES])
            raise SystemExit(
                "Falha na carga, tabelas em uso mantidas: " + "; ".join(mismatches)
            )
        with stage("trocando tabelas"):
            swap_tables(cur, config.database)
        with stage("recriando a procedure"):
            for statement in other_statements:
                cur.execute(statement)
        grant_app_user(cur, config.database)
        record_load(cur, tables, digest, time.perf_counter() - started)
        conn.commit()
        smoke_test(cur)
    print(f"carga concluída em {time.perf_counter() - started:.1f}s: {config.target}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--testar",
        action="store_true",
        help="só testa a conexão e as permissões da conta de carga",
    )
    parser.add_argument(
        "--forcar-carga",
        action="store_true",
        help="recarrega mesmo se a gold for igual à da última carga",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        config = mysql_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    try:
        if args.testar:
            run_check(config)
        else:
            run_load(config, args.forcar_carga)
    except (ConfigError, pymysql.err.MySQLError, OSError) as exc:
        print(describe_error(exc, config), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        if type(exc).__module__.startswith("sshtunnel"):
            print(describe_error(exc, config), file=sys.stderr)
            sys.exit(1)
        raise


if __name__ == "__main__":
    main()
