#!/usr/bin/env python3
"""Generate the static site in dist/ from data/clippings.db.

Pages: index (dashboard), books/<slug>/, quotes/, revise/.
Styles are compiled separately by Tailwind (see package.json `build:css`).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import tomllib
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent.parent

# Fallback covers for books without a real one: (gradient start, end, ink), fixed per book id.
COVERS = [
    ("#1f2f4d", "#3c5a8a", "#eef3fb"),  # navy
    ("#25443a", "#4d7a63", "#eef7f2"),  # pine
    ("#54262f", "#8a4552", "#fbeff1"),  # claret
    ("#2c2d31", "#5b5d66", "#f4f4f6"),  # graphite
    ("#3e3a2a", "#7a7350", "#f8f6ea"),  # olive
    ("#233a44", "#3f6c7c", "#edf6f9"),  # petrol
    ("#3a2b45", "#6a4d80", "#f6f0fa"),  # aubergine
    ("#42342b", "#7b6152", "#f8f2ee"),  # walnut
]


def load_site_config() -> dict:
    defaults = {"title": "Marginalia", "tagline": "Lines worth keeping.", "author": ""}
    path = ROOT / "site.toml"
    if path.exists():
        defaults.update(tomllib.loads(path.read_text(encoding="utf-8")))
    return defaults


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "book"


def capitalize_first(text: str) -> str:
    """Kindle highlights often start mid-sentence in lowercase; capitalise the first letter for display.

    Leaves words like "iPhone" or "eBay" (lowercase followed by uppercase) alone.
    """
    for i, ch in enumerate(text):
        if ch.isalpha():
            if ch.islower() and not text[i + 1 : i + 2].isupper():
                return text[:i] + ch.upper() + text[i + 1 :]
            return text
    return text


def load_library(db_path: Path) -> tuple[list[dict], list[dict]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    books, used_slugs = {}, set()
    for row in conn.execute("SELECT id, title, subtitle, author, isbn, cover_file FROM books ORDER BY id"):
        slug = slugify(row["title"])
        if slug in used_slugs:
            slug = f"{slug}-{row['id']}"
        used_slugs.add(slug)
        start, end, ink = COVERS[(row["id"] - 1) % len(COVERS)]
        books[row["id"]] = {
            **dict(row),
            "slug": slug,
            "cover": {"start": start, "end": end, "ink": ink},
            # Only reference a cover file that actually ships with the site.
            "cover_image": row["cover_file"] if row["cover_file"] and (ROOT / "static" / row["cover_file"]).exists() else None,
            "quotes": [],
        }

    quotes = []
    rows = conn.execute(
        "SELECT id, book_id, kind, page, loc_start, added_at, text FROM clippings "
        "WHERE hidden_reason IS NULL ORDER BY book_id, loc_start, added_at"
    )
    for row in rows:
        book = books[row["book_id"]]
        quote = {
            **dict(row),
            "text": capitalize_first(row["text"]),
            "book_title": book["title"],
            "book_slug": book["slug"],
            "author": book["author"],
            "day": row["added_at"][:10] if row["added_at"] else None,
        }
        book["quotes"].append(quote)
        quotes.append(quote)

    for book in books.values():
        days = sorted(q["added_at"] for q in book["quotes"] if q["added_at"])
        book["count"] = len(book["quotes"])
        book["first_at"] = days[0] if days else None
        book["last_at"] = days[-1] if days else None

    library = sorted((b for b in books.values() if b["quotes"]), key=lambda b: b["last_at"] or "", reverse=True)
    quotes.sort(key=lambda q: q["added_at"] or "", reverse=True)
    return library, quotes


def longest_streak(days: set[date]) -> int:
    best = run = 0
    previous = None
    for day in sorted(days):
        run = run + 1 if previous and day - previous == timedelta(days=1) else 1
        best, previous = max(best, run), day
    return best


def heat_level(count: int) -> int:
    return 0 if count == 0 else 1 if count <= 2 else 2 if count <= 5 else 3 if count <= 10 else 4


def build_heatmap(quotes: list[dict], today: date) -> dict:
    """GitHub-style grid: columns are weeks (Sunday first), rows are weekdays."""
    per_day = Counter(date.fromisoformat(q["day"]) for q in quotes if q["day"])
    first = today - timedelta(days=52 * 7)
    first -= timedelta(days=(first.weekday() + 1) % 7)  # back up to the Sunday
    weeks, months, day, col = [], [], first, 0
    while day <= today:
        cells = []
        for _ in range(7):
            if day <= today:
                cells.append({"date": day.isoformat(), "count": per_day[day], "level": heat_level(per_day[day])})
            else:
                cells.append(None)
            day += timedelta(days=1)
        first_of_month = next((c for c in cells if c and c["date"].endswith("-01")), None)
        if first_of_month or not months:
            label_date = date.fromisoformat(first_of_month["date"] if first_of_month else cells[0]["date"])
            months.append({"col": col + 1, "label": label_date.strftime("%b")})
        weeks.append(cells)
        col += 1
    return {"weeks": weeks, "months": months, "total": sum(per_day[d] for d in per_day if d >= first)}


def compute_stats(library: list[dict], quotes: list[dict]) -> dict:
    days = {date.fromisoformat(q["day"]) for q in quotes if q["day"]}
    top = max(library, key=lambda b: b["count"], default=None)
    return {
        "quotes": len(quotes),
        "books": len(library),
        "days": len(days),
        "streak": longest_streak(days),
        "top_book": top,
    }


def fmt_date(value: str | None) -> str:
    if not value:
        return ""
    d = datetime.fromisoformat(value)
    return f"{d:%b} {d.day}, {d.year}"


def fmt_date_long(value: str) -> str:
    d = datetime.fromisoformat(value)
    return f"{d:%A}, {d:%b} {d.day}, {d.year}"


def fmt_range(book: dict) -> str:
    start, end = fmt_date(book["first_at"]), fmt_date(book["last_at"])
    return start if start == end else f"{start} – {end}"


def json_for_script(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c").replace("&", "\\u0026")


def build(db_path: Path, out: Path, today: date) -> None:
    library, quotes = load_library(db_path)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(["html"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["datefmt"] = fmt_date
    env.filters["datelong"] = fmt_date_long
    env.filters["daterange"] = fmt_range

    site = load_site_config()
    payload = [
        {"text": q["text"], "book": q["book_title"], "slug": q["book_slug"], "author": q["author"], "page": q["page"]}
        for q in quotes
    ]
    seed = today.toordinal()
    # The hero quote should fit a glance, so prefer short ones.
    hero_pool = [q for q in quotes if len(q["text"]) <= 240] or quotes
    shared = {
        "site": site,
        "built_on": fmt_date(today.isoformat()),
        "library": library,
        "quotes_json": json_for_script(payload),
    }

    def render(name: str, target: str, active: str, **ctx: object) -> None:
        path = out / target
        path.parent.mkdir(parents=True, exist_ok=True)
        depth = len(Path(target).parts) - 1
        html = env.get_template(name).render(root="../" * depth, active=active, **shared, **ctx)
        path.write_text(html, encoding="utf-8")

    render(
        "index.html", "index.html", "home",
        stats=compute_stats(library, quotes),
        heatmap=build_heatmap(quotes, today),
        daily=hero_pool[seed % len(hero_pool)] if hero_pool else None,
        recent=quotes[:6],
    )
    render("library.html", "library/index.html", "library")
    render("quotes.html", "quotes/index.html", "quotes", quotes=quotes)
    render("revise.html", "revise/index.html", "revise")
    for book in library:
        render("book.html", f"books/{book['slug']}/index.html", "library", book=book)

    shutil.copytree(ROOT / "static", out, dirs_exist_ok=True)
    (out / ".nojekyll").touch()
    print(f"built {len(library)} books / {len(quotes)} quotes -> {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "clippings.db")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build(args.db, args.out, date.today())
