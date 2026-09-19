#!/usr/bin/env python3
"""Curate what appears on the site without losing anything from the database.

  curate.py list [--hidden | --all] [--book TEXT]   show clippings with their ids
  curate.py hide ID [ID...] --reason "incomplete"   keep it in the db, drop it from the site
  curate.py restore ID [ID...]                      show it again

Hidden clippings survive re-ingesting the same My Clippings.txt (see ingest.py).
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from ingest import DEFAULT_DB, connect


def list_clippings(conn: sqlite3.Connection, show: str, book: str | None) -> list[tuple]:
    where = {"visible": "c.hidden_reason IS NULL", "hidden": "c.hidden_reason IS NOT NULL", "all": "1=1"}[show]
    params: list[str] = []
    if book:
        where += " AND b.title LIKE ?"
        params.append(f"%{book}%")
    return conn.execute(
        f"""SELECT c.id, b.title, c.page, c.hidden_reason, c.text
            FROM clippings c JOIN books b ON b.id = c.book_id
            WHERE {where} ORDER BY b.id, c.loc_start""",
        params,
    ).fetchall()


def set_hidden(conn: sqlite3.Connection, ids: list[int], reason: str | None) -> int:
    marks = ",".join("?" * len(ids))
    changed = conn.execute(
        f"UPDATE clippings SET hidden_reason = ? WHERE id IN ({marks})", [reason, *ids]
    ).rowcount
    conn.commit()
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list")
    group = listing.add_mutually_exclusive_group()
    group.add_argument("--hidden", action="store_true")
    group.add_argument("--all", action="store_true")
    listing.add_argument("--book", help="only books whose title contains this text")

    hide = commands.add_parser("hide")
    hide.add_argument("ids", nargs="+", type=int)
    hide.add_argument("--reason", required=True, help='e.g. "incomplete" or "duplicate"')

    restore = commands.add_parser("restore")
    restore.add_argument("ids", nargs="+", type=int)

    args = parser.parse_args(argv)
    conn = connect(args.db)

    if args.command == "list":
        show = "hidden" if args.hidden else "all" if args.all else "visible"
        for id_, title, page, reason, text in list_clippings(conn, show, args.book):
            flag = f" [hidden: {reason}]" if reason else ""
            print(f"{id_:>4}  {title[:28]:<28} p{page or '-':<4}{flag} {text[:90]!r}")
    elif args.command == "hide":
        print(f"hidden {set_hidden(conn, args.ids, args.reason)} clipping(s): {args.reason}")
    else:
        print(f"restored {set_hidden(conn, args.ids, None)} clipping(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
