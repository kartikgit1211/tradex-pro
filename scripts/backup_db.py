"""Online SQLite WAL-safe database backup utility."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def backup_sqlite_db(source: Path, dest: Path) -> None:
    """Create a consistent online backup of a SQLite WAL database."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(source)) as src_conn, sqlite3.connect(str(dest)) as dst_conn:
        src_conn.backup(dst_conn)


def main() -> None:
    parser = argparse.ArgumentParser(description="Backup SQLite database safely.")
    parser.add_argument("--source", default="storage/tradex_pro.db")
    parser.add_argument("--dest", default="storage/backups/tradex_pro_backup.db")
    args = parser.parse_args()
    backup_sqlite_db(Path(args.source), Path(args.dest))
    print(f"Backed up {args.source} -> {args.dest}")


if __name__ == "__main__":
    main()
