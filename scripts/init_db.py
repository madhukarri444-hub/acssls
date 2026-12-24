"""Initialize the ACSSLS SQLite database (schema + default calibration).

Usage:
    python scripts/init_db.py [--db PATH]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acssls import config  # noqa: E402
from acssls.database import Database  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Initialize the ACSSLS SQLite database.")
    parser.add_argument("--db", default=None, help="Database file path (default: data/acssls.db or ACSSLS_DB_PATH)")
    args = parser.parse_args(argv)

    config.ensure_dirs()
    db = Database(args.db)
    active = db.get_active_calibration()
    with db.connection() as conn:
        tables = [r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
    print(f"Database ready: {db.path}")
    print(f"Tables ({len(tables)}): {', '.join(tables)}")
    print(f"Calibrations: {len(db.list_calibrations())} (active: #{active.id} '{active.name}')")
    print(f"Surveys: {len(db.list_surveys())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
