#!/usr/bin/env python3
"""Merge a Kindle "My Clippings.txt" into the SQLite database.

Safe to run repeatedly with the same or newer exports:
  * new highlights are added
  * exact repeats are skipped
  * Kindle stores every edit of a highlight as a new entry, so when a longer
    highlight overlaps a shorter one it replaces it (and vice versa: a shorter
    one is skipped if a longer one is already stored)
  * rows are never deleted just because they are missing from the file, so
    clearing your Kindle does not lose history
  * clippings hidden with curate.py stay hidden: they still count as "already
    present", so re-ingesting the same file does not bring them back

Usage: ingest.py "My Clippings.txt" [more files...] [--db data/clippings.db]
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "clippings.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id        INTEGER PRIMARY KEY,
    raw_title TEXT NOT NULL UNIQUE,   -- exactly as Kindle writes it; identity of the book
    title     TEXT NOT NULL,
    subtitle  TEXT,
    author    TEXT,
    isbn         TEXT,                -- ISBN-13 of the matched edition (see enrich.py)
    cover_file   TEXT,                -- path under static/, e.g. covers/9780671700751.jpg
    cover_source TEXT                 -- where the cover came from
);
CREATE TABLE IF NOT EXISTS clippings (
    id        INTEGER PRIMARY KEY,
    book_id   INTEGER NOT NULL REFERENCES books(id),
    kind      TEXT NOT NULL CHECK (kind IN ('highlight', 'note')),
    page      TEXT,
    loc_start INTEGER,
    loc_end   INTEGER,
    added_at  TEXT,                   -- ISO 8601, local time as shown on the Kindle
    text      TEXT NOT NULL,
    hidden_reason TEXT                -- NULL = shown on the site; otherwise why it was curated out
);
CREATE INDEX IF NOT EXISTS idx_clippings_book ON clippings(book_id, loc_start);
CREATE INDEX IF NOT EXISTS idx_clippings_added ON clippings(added_at);
"""

SEPARATOR = "=========="
AUTHOR_RE = re.compile(r"\s*\(([^()]*)\)\s*$")
DATE_FORMATS = ("%A, %B %d, %Y %I:%M:%S %p", "%A, %d %B %y %H:%M:%S", "%A, %d %B %Y %H:%M:%S")


@dataclass
class Clipping:
    raw_title: str
    kind: str
    page: str | None
    loc_start: int | None
    loc_end: int | None
    added_at: str | None
    text: str


@dataclass
class Stats:
    added: int = 0
    replaced: int = 0
    skipped: int = 0
    ignored: int = 0  # bookmarks and empty entries


def parse_clippings(raw: str) -> list[Clipping]:
    entries = []
    for block in raw.replace("\ufeff", "").replace("\r\n", "\n").split(SEPARATOR):
        lines = [line for line in block.strip("\n").split("\n")]
        if len(lines) < 2 or not lines[0].strip():
            continue
        entries.append(_parse_entry(lines[0].strip(), lines[1].strip(), "\n".join(lines[2:]).strip()))
    return entries


def _parse_entry(raw_title: str, meta: str, text: str) -> Clipping:
    kind_match = re.search(r"Your (\w+)", meta)
    kind = kind_match.group(1).lower() if kind_match else "unknown"
    page = re.search(r"page ([\w-]+)", meta)
    loc = re.search(r"[Ll]ocation (\d+)(?:-(\d+))?", meta)
    added = re.search(r"Added on (.+)$", meta)
    loc_start = int(loc.group(1)) if loc else None
    loc_end = int(loc.group(2) or loc.group(1)) if loc else None
    return Clipping(
        raw_title=raw_title,
        kind=kind,
        page=page.group(1) if page else None,
        loc_start=loc_start,
        loc_end=loc_end,
        added_at=_parse_date(added.group(1).strip()) if added else None,
        text=text,
    )


def _parse_date(value: str) -> str | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def split_title(raw_title: str) -> tuple[str, str | None, str | None]:
    """'Main: Sub (Last, First)' -> ('Main', 'Sub', 'First Last')."""
    title, author = raw_title.strip(), None
    match = AUTHOR_RE.search(title)
    if match:
        title, author = title[: match.start()].strip(), _format_author(match.group(1))
    subtitle = None
    if ": " in title:
        title, subtitle = (part.strip() for part in title.split(": ", 1))
    return title, subtitle, author


def _format_author(value: str) -> str:
    authors = [a.strip() for a in value.split(";") if a.strip()]
    flipped = []
    for a in authors:
        if a.count(",") == 1:  # Kindle's "Last, First"
            last, first = (p.strip() for p in a.split(","))
            a = f"{first} {last}"
        flipped.append(a)
    return ", ".join(flipped)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _ensure_columns(conn, "clippings", {"hidden_reason": "TEXT"})
    _ensure_columns(conn, "books", {"isbn": "TEXT", "cover_file": "TEXT", "cover_source": "TEXT"})
    return conn


def _ensure_columns(conn: sqlite3.Connection, table: str, wanted: dict[str, str]) -> None:
    """Add columns that a database created by an older version does not have yet."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, sql_type in wanted.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
    conn.commit()


def _upsert_book(conn: sqlite3.Connection, raw_title: str) -> int:
    title, subtitle, author = split_title(raw_title)
    conn.execute(
        """INSERT INTO books (raw_title, title, subtitle, author) VALUES (?, ?, ?, ?)
           ON CONFLICT(raw_title) DO UPDATE SET title=excluded.title,
               subtitle=excluded.subtitle, author=excluded.author""",
        (raw_title, title, subtitle, author),
    )
    return conn.execute("SELECT id FROM books WHERE raw_title = ?", (raw_title,)).fetchone()[0]


def merge(conn: sqlite3.Connection, clippings: list[Clipping]) -> Stats:
    stats = Stats()
    for c in clippings:
        if c.kind not in ("highlight", "note") or not c.text:
            stats.ignored += 1
            continue
        book_id = _upsert_book(conn, c.raw_title)
        overlapping = _overlapping(conn, book_id, c)
        new_text = _norm(c.text)
        if any(new_text in _norm(text) for _, text in overlapping):
            stats.skipped += 1
            continue
        superseded = [row_id for row_id, text in overlapping if _norm(text) in new_text]
        if superseded:
            marks = ",".join("?" * len(superseded))
            conn.execute(f"DELETE FROM clippings WHERE id IN ({marks})", superseded)
            stats.replaced += len(superseded)
        conn.execute(
            """INSERT INTO clippings (book_id, kind, page, loc_start, loc_end, added_at, text)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (book_id, c.kind, c.page, c.loc_start, c.loc_end, c.added_at, c.text),
        )
        stats.added += 1
    conn.commit()
    return stats


def _overlapping(conn: sqlite3.Connection, book_id: int, c: Clipping) -> list[tuple[int, str]]:
    if c.loc_start is None:
        rows = conn.execute(
            "SELECT id, text FROM clippings WHERE book_id = ? AND kind = ?", (book_id, c.kind)
        )
    else:
        rows = conn.execute(
            """SELECT id, text FROM clippings WHERE book_id = ? AND kind = ?
               AND (loc_start IS NULL OR (loc_start <= ? AND loc_end >= ?))""",
            (book_id, c.kind, c.loc_end, c.loc_start),
        )
    return rows.fetchall()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path, help="My Clippings.txt export(s)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"SQLite file (default: {DEFAULT_DB})")
    args = parser.parse_args(argv)

    conn = connect(args.db)
    for path in args.files:
        stats = merge(conn, parse_clippings(path.read_text(encoding="utf-8-sig")))
        print(
            f"{path.name}: {stats.added} added, {stats.replaced} replaced by longer version, "
            f"{stats.skipped} already present, {stats.ignored} ignored"
        )
    books, quotes = conn.execute("SELECT (SELECT COUNT(*) FROM books), (SELECT COUNT(*) FROM clippings)").fetchone()
    print(f"{args.db}: {quotes} clippings across {books} books")
    return 0


if __name__ == "__main__":
    sys.exit(main())
