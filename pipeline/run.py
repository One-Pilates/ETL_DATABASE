"""Atualiza o snapshot da AACT, monta a gold e carrega no banco oficial do .env."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from download_aact import ensure_sources
from pubmed_cache import export_cache
from settings import config_problems, load_env, missing_config_message

load_env()

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "clinical_trials.duckdb"


def run_script(name: str, *args: str) -> None:
    script = ROOT / "pipeline" / name
    print(f"\n=== {' '.join([name, *args])} ===", flush=True)
    result = subprocess.run([sys.executable, str(script), *args], cwd=ROOT)
    if result.returncode:
        sys.exit(result.returncode)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="refaz silver e gold com o snapshot atual, sem baixar nem recarregar a raw",
    )
    parser.add_argument(
        "--sem-banco",
        action="store_true",
        help="só monta a gold no DuckDB, sem carregar no MySQL",
    )
    parser.add_argument(
        "--forcar-carga",
        action="store_true",
        help="recarrega o MySQL mesmo se a gold for igual à da última carga",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.sem_banco:
        if config_problems():
            print(missing_config_message(), file=sys.stderr)
            sys.exit(1)
        run_script("load_mysql.py", "--testar")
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
    if args.sem_banco:
        print("--sem-banco: carga no MySQL pulada.", flush=True)
    else:
        run_script("load_mysql.py", *(["--forcar-carga"] if args.forcar_carga else []))
    print(f"gold pronta em {DB_PATH}")


if __name__ == "__main__":
    main()
