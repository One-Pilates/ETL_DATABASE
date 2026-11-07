"""Atualiza o snapshot da AACT e deixa a gold pronta com um comando."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from download_aact import ensure_sources
from pubmed_cache import export_cache

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"
MYSQL_VARS = (
    "MYSQL_HOST",
    "MYSQL_PORT",
    "MYSQL_USER",
    "MYSQL_PASSWORD",
    "MYSQL_DATABASE",
)


def run_script(name: str) -> None:
    script = ROOT / "pipeline" / name
    print(f"\n=== {name} ===", flush=True)
    subprocess.run([sys.executable, str(script)], cwd=ROOT, check=True)


def mysql_ready() -> bool:
    return all(os.environ.get(name) for name in MYSQL_VARS)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="refaz silver e gold com o snapshot atual, sem baixar nem recarregar a raw",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    name, changed = ensure_sources()
    if changed or not DB_PATH.is_file():
        print(f"refazendo a base a partir de {name}", flush=True)
        export_cache(DB_PATH)
        run_script("ingest_raw.py")
        run_script("build_silver.py")
        run_script("build_gold.py")
    elif args.rebuild:
        print(f"refazendo silver e gold do snapshot {name}", flush=True)
        run_script("build_silver.py")
        run_script("build_gold.py")
    else:
        print(
            f"snapshot {name} já carregado. Pulando raw, silver e gold. "
            "Use --rebuild para refazer silver e gold.",
            flush=True,
        )
    run_script("fetch_pubmed.py")
    if mysql_ready():
        run_script("load_mysql.py")
    else:
        print(
            "MySQL pulado. Defina MYSQL_HOST, MYSQL_PORT, MYSQL_USER, "
            "MYSQL_PASSWORD e MYSQL_DATABASE para copiar a gold.",
            flush=True,
        )
    print(f"gold pronta em {DB_PATH}")


if __name__ == "__main__":
    main()
