"""supplier-risk db: create, migrate and seed the database at DATABASE_URL.

supplier-risk db init                         migrate to the latest schema (creates a SQLite file)
supplier-risk db import-suppliers [file.csv]  upsert suppliers and their POs (default: data/suppliers.csv)
supplier-risk db import-run <file.json>       import a saved run; importing it again changes nothing
supplier-risk db seed                         all three, with the committed sample run (idempotent)
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

from supplier_risk import config
from supplier_risk.adapters.persistence.files.run_files import read_run
from supplier_risk.adapters.persistence.sql import migrate
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.application.master_data import import_orders
from supplier_risk.application.ports import RunExistsError, RunIntegrityError
from supplier_risk.application.runs import import_run


def describe(url: str) -> str:
    """The URL without its password, for messages."""
    return make_url(url).render_as_string(hide_password=True)


def init(url: str) -> None:
    migrate.upgrade(url)
    print(f"database {describe(url)} is at the latest schema")


def import_suppliers(url: str, path: Path) -> None:
    orders = CsvSupplierSource(path).orders()
    written = import_orders(SqlUnitOfWork(url), orders)
    print(f"{len(orders)} supplier(s) in {path}: {written} added or updated, {len(orders) - written} unchanged")


def import_run_file(url: str, path: Path) -> None:
    run = read_run(path)
    try:
        outcome = import_run(SqlUnitOfWork(url), run)
    except (RunExistsError, RunIntegrityError) as exc:
        sys.exit(f"not imported: {exc}")
    print(f"{outcome}: run {run.run_id} from {path}")


def seed(url: str) -> None:
    init(url)
    import_suppliers(url, config.DATA_CSV)
    import_run_file(url, config.SAMPLE_RUN_PATH)


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="supplier-risk db", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="migrate the database to the latest schema")
    sup = sub.add_parser("import-suppliers", help="upsert suppliers and their POs from a CSV")
    sup.add_argument("path", nargs="?", type=Path, default=config.DATA_CSV)
    run = sub.add_parser("import-run", help="import a saved run (JSON); idempotent")
    run.add_argument("path", type=Path)
    sub.add_parser("seed", help="init + import the suppliers CSV + import the committed sample run")
    args = p.parse_args(argv)
    url = config.DATABASE_URL
    if args.command == "init":
        init(url)
    elif args.command == "import-suppliers":
        import_suppliers(url, args.path)
    elif args.command == "import-run":
        import_run_file(url, args.path)
    else:
        seed(url)
