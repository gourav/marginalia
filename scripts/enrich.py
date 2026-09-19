#!/usr/bin/env python3
"""Find each book's ISBN and cover image from its title + author.

Matching uses the Google Books API (needs GOOGLE_BOOKS_API_KEY, from the environment or
a gitignored .env file). Covers come from Open Library by ISBN, falling back to Google.
Images are saved under static/covers/ and committed, so the deployed site never calls
either service.

  enrich.py --dry-run                     show what would be matched, change nothing
  enrich.py                               enrich every book that has no cover yet
  enrich.py --book "Learning Go" --force  redo one book
  enrich.py --book "Learning Go" --isbn <ISBN-13>
                                          pin the edition when the automatic match is wrong
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from ingest import DEFAULT_DB, connect

ROOT = Path(__file__).resolve().parent.parent
COVERS_DIR = ROOT / "static" / "covers"
USER_AGENT = "marginalia/0.1 (+https://github.com/gourav/marginalia)"
ACCEPT_SCORE = 0.85
PAUSE = 0.5  # seconds between image requests
MIN_COVER_WIDTH = 150  # anything narrower is a thumbnail or a "no image" placeholder
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8}


# ── Matching (pure, no network) ──────────────────────────────────────────────

def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("&", " and ")).strip()


def split_edition(title: str) -> tuple[str, int | None]:
    """'Learning Go, 2nd Edition' -> ('Learning Go', 2)."""
    match = re.search(r",?\s*(?:(\d+)(?:st|nd|rd|th)|(" + "|".join(ORDINALS) + r"))\s+edition\b", title, re.I)
    if not match:
        return title.strip(), None
    number = int(match.group(1)) if match.group(1) else ORDINALS[match.group(2).lower()]
    return (title[: match.start()] + title[match.end():]).strip(" ,"), number


def editions_mentioned(text: str) -> set[int]:
    found = {int(n) for n in re.findall(r"(\d+)(?:st|nd|rd|th)\s+edition", text, re.I)}
    found |= {ORDINALS[w.lower()] for w in re.findall(r"\b(" + "|".join(ORDINALS) + r")\s+edition", text, re.I)}
    return found


def isbn10_to_13(isbn10: str) -> str:
    digits = "978" + isbn10[:9]
    check = (10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits)) % 10) % 10
    return digits + str(check)


def volume_isbn(volume: dict) -> str | None:
    ids = {i["type"]: i["identifier"] for i in volume["volumeInfo"].get("industryIdentifiers", [])}
    if "ISBN_13" in ids:
        return ids["ISBN_13"]
    return isbn10_to_13(ids["ISBN_10"]) if "ISBN_10" in ids else None


def last_names(authors: list[str]) -> set[str]:
    return {norm(a).split()[-1] for a in authors if norm(a)}


def score_volume(book: dict, volume: dict) -> float:
    """0..1+ confidence that `volume` is the book. 0 means the authors disagree."""
    info = volume["volumeInfo"]
    wanted_authors = last_names([a for a in re.split(r",\s*", book["author"] or "") if a])
    if wanted_authors and not (wanted_authors & last_names(info.get("authors", []))):
        return 0.0

    base_title, wanted_edition = split_edition(book["title"])
    want = norm(base_title)
    got_title = norm(info.get("title", ""))
    got_full = norm(f"{info.get('title', '')} {info.get('subtitle', '')}")
    similarity = max(SequenceMatcher(None, want, got_title).ratio(), SequenceMatcher(None, want, got_full).ratio())
    if got_full.startswith(want + " "):  # ours is the main title, theirs adds a subtitle
        similarity = max(similarity, 0.95)
    if book.get("subtitle"):
        similarity = max(similarity, SequenceMatcher(None, norm(f"{base_title} {book['subtitle']}"), got_full).ratio())

    # "SAA-C02" is not "SAA-C03": codes and numbers in the title must appear verbatim.
    codes = {t for t in want.split() if any(c.isdigit() for c in t)}
    if codes and not codes <= set(got_full.split()):
        return 0.0

    score = similarity
    if not volume_isbn(volume):
        score -= 0.3
    if info.get("language", "en") != "en":
        score -= 0.2
    if info.get("imageLinks"):
        score += 0.03
    return score


def volume_text(volume: dict) -> str:
    info = volume["volumeInfo"]
    return f"{info.get('title', '')} {info.get('subtitle', '')} {info.get('description', '')[:300]}"


def volume_year(volume: dict) -> int:
    date = volume["volumeInfo"].get("publishedDate", "")
    return int(date[:4]) if date[:4].isdigit() else 0


@dataclass
class Match:
    score: float
    volume: dict
    # exact: no edition asked for | stated: volume says it is that edition
    # inferred: Nth-oldest publication year | approximate: asked edition not found, closest used
    basis: str
    # Other volumes of the same book, closest older editions first; used only for cover art.
    alternates: list = field(default_factory=list)


def older_first(chosen: dict, same_work: list[tuple[float, dict]]) -> list[dict]:
    year = volume_year(chosen)
    others = [v for _, v in same_work if v is not chosen]
    return sorted(others, key=lambda v: (volume_year(v) > year, -volume_year(v)))


def pick_best(book: dict, volumes: list[dict]) -> Match | None:
    scored = sorted(((score_volume(book, v), i, v) for i, v in enumerate(volumes)), key=lambda t: (-t[0], t[1]))
    same_work = [(score, v) for score, _, v in scored if score >= ACCEPT_SCORE]
    if not same_work:
        return None

    def result(pair: tuple[float, dict], basis: str) -> Match:
        return Match(pair[0], pair[1], basis, older_first(pair[1], same_work))

    _, wanted = split_edition(book["title"])
    if wanted is None:
        return result(same_work[0], "exact")

    stated = [(sc, v) for sc, v in same_work if wanted in editions_mentioned(volume_text(v))]
    if stated:
        return result(stated[0], "stated")

    # Volumes that announce a different edition are out; the rest are ordered by publication year.
    unlabelled = [(sc, v) for sc, v in same_work if not editions_mentioned(volume_text(v))]
    years = sorted({volume_year(v) for _, v in unlabelled if volume_year(v)})
    if len(years) >= wanted:
        target_year = years[wanted - 1]
        return result(next((sc, v) for sc, v in unlabelled if volume_year(v) == target_year), "inferred")

    pool = unlabelled or same_work
    return result(max(pool, key=lambda t: volume_year(t[1])), "approximate")


# ── Images ───────────────────────────────────────────────────────────────────

def image_extension(data: bytes) -> str | None:
    return "jpg" if data[:2] == b"\xff\xd8" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else None


def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of a JPEG or PNG, without needing an imaging library."""
    if image_extension(data) == "png":
        return struct.unpack(">II", data[16:24])
    if image_extension(data) == "jpg":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):  # start-of-frame: height, width
                height, width = struct.unpack(">HH", data[i + 5 : i + 9])
                return width, height
            i += 2 + struct.unpack(">H", data[i + 2 : i + 4])[0]
    return None


# ── Network ──────────────────────────────────────────────────────────────────

def http_get(url: str, retries: int = 4) -> bytes | None:
    """GET with backoff on rate limits and flaky connections. None means 404."""
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            if error.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries:
                raise
        time.sleep(2 ** (attempt + 1))
    return None


def load_api_key() -> str:
    key = os.environ.get("GOOGLE_BOOKS_API_KEY")
    env_file = ROOT / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GOOGLE_BOOKS_API_KEY":
                key = value.strip().strip("\"'")
    if not key:
        sys.exit("GOOGLE_BOOKS_API_KEY is not set. Put it in .env (gitignored) or export it.")
    return key


def search_google(query: str, key: str) -> list[dict]:
    params = urllib.parse.urlencode({"q": query, "maxResults": 10, "printType": "books", "key": key})
    body = http_get(f"https://www.googleapis.com/books/v1/volumes?{params}")
    return json.loads(body).get("items", []) if body else []


def find_volumes(book: dict, key: str, isbn: str | None) -> list[dict]:
    if isbn:
        return search_google(f"isbn:{isbn}", key)
    base_title, edition = split_edition(book["title"])
    surname = sorted(last_names([a for a in re.split(r",\s*", book["author"] or "") if a]))[:1]
    queries = [f'intitle:"{base_title}"' + (f' inauthor:"{surname[0]}"' if surname else "")]
    if edition:  # publishers rarely put the edition in the metadata title, so also search by wording
        ordinal = next(word for word, n in ORDINALS.items() if n == edition)
        queries.append(f"{base_title} {' '.join(surname)} {ordinal} edition")
    seen, volumes = set(), []
    for i, query in enumerate(queries):
        if i:
            time.sleep(1)
        for volume in search_google(query, key):
            if volume["id"] not in seen:
                seen.add(volume["id"])
                volumes.append(volume)
    return volumes


def fetch_cover(isbn: str | None, volume: dict, get=None) -> tuple[bytes, str, str] | None:
    """(image bytes, extension, source) from the first source that yields a real cover."""
    get = get or http_get
    candidates = []
    if isbn:
        candidates.append(("openlibrary", f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg?default=false"))
    candidates.append((
        "google",
        f"https://books.google.com/books/content?id={volume['id']}&printsec=frontcover&img=1&zoom=3&source=gbs_api",
    ))
    thumb = volume["volumeInfo"].get("imageLinks", {}).get("thumbnail")
    if thumb:
        candidates.append(("google", thumb.replace("http://", "https://")))
    for source, url in candidates:
        data = get(url)
        time.sleep(PAUSE)
        size = image_size(data) if data else None
        if size and size[0] >= MIN_COVER_WIDTH and image_extension(data):
            return data, image_extension(data), source
    return None


MAX_ALTERNATES = 4


def fetch_best_cover(match: Match, get=None) -> tuple[bytes, str, str, dict] | None:
    """Cover of the matched edition, else of another edition of the same book (older ones first).

    The last item is the volume the image actually belongs to.
    """
    for volume in [match.volume, *match.alternates[:MAX_ALTERNATES]]:
        found = fetch_cover(volume_isbn(volume), volume, get)
        if found:
            return (*found, volume)
    return None


# ── CLI ──────────────────────────────────────────────────────────────────────

def describe(volume: dict) -> str:
    info = volume["volumeInfo"]
    title = info.get("title", "?") + (f": {info['subtitle']}" if info.get("subtitle") else "")
    return f"{title!r} by {', '.join(info.get('authors', ['?']))} ({info.get('publishedDate', '?')[:4]})"


BASIS_NOTE = {
    "exact": "",
    "stated": "  [edition confirmed from its metadata]",
    "inferred": "  [edition inferred from publication order - double-check]",
    "approximate": "  [WANTED A DIFFERENT EDITION - not found]",
}


def enrich_book(conn: sqlite3.Connection, book: dict, key: str, isbn: str | None, dry_run: bool) -> bool:
    volumes = find_volumes(book, key, isbn)
    match = Match(1.0, volumes[0], "exact") if isbn and volumes else None if isbn else pick_best(book, volumes)
    if not match:
        print(f"  \u2717 no confident match for {book['title']!r}")
        for v in sorted(volumes, key=lambda v: -score_volume(book, v))[:3]:
            print(f"      candidate {score_volume(book, v):.2f}  {describe(v)}")
        return False

    found_isbn = volume_isbn(match.volume)
    print(f"  \u2713 {book['title']!r}\n      \u2192 {describe(match.volume)}  ISBN {found_isbn}  "
          f"(confidence {match.score:.2f}){BASIS_NOTE[match.basis]}")
    if match.basis == "approximate":
        print("      The ISBN will NOT be saved (wrong edition); only the cover is used. "
              f"Pin the right one with: enrich.py --book \"{book['title'][:30]}\" --isbn <ISBN>")
    if dry_run or not found_isbn:
        return True

    cover = fetch_best_cover(match)
    if cover:
        data, ext, source, cover_volume = cover
        width, height = image_size(data)
        other_edition = cover_volume is not match.volume
        cover_id = volume_isbn(cover_volume) or cover_volume["id"]
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        cover_file = f"covers/{cover_id}.{ext}"
        (ROOT / "static" / cover_file).write_bytes(data)
        if other_edition:
            source = f"{source} (other edition, {volume_year(cover_volume) or '?'})"
        print(f"      cover: {width}x{height} from {source} -> static/{cover_file}")
        if other_edition:
            print("      (no usable cover for the matched edition, so another edition's cover is used)")
    else:
        cover_file, source = None, None
        print("      cover: none found for any edition (the generated cover will be used)")
    saved_isbn = None if match.basis == "approximate" else found_isbn
    conn.execute(
        "UPDATE books SET isbn = ?, cover_file = ?, cover_source = ? WHERE id = ?",
        (saved_isbn, cover_file, source, book["id"]),
    )
    conn.commit()
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--book", help="only books whose title contains this text")
    parser.add_argument("--isbn", help="use this ISBN instead of searching (requires --book matching one book)")
    parser.add_argument("--force", action="store_true", help="redo books that already have a cover")
    parser.add_argument("--dry-run", action="store_true", help="show matches without downloading or saving")
    args = parser.parse_args(argv)

    conn = connect(args.db)
    conn.row_factory = sqlite3.Row
    books = [dict(r) for r in conn.execute("SELECT * FROM books ORDER BY id")]
    if args.book:
        books = [b for b in books if args.book.lower() in b["title"].lower()]
    elif not args.force:
        books = [b for b in books if not b["cover_file"]]
    if args.isbn and len(books) != 1:
        sys.exit("--isbn needs --book to match exactly one book")
    if not books:
        print("Nothing to do: every book already has a cover (use --force to redo).")
        return 0

    key = load_api_key()
    matched = 0
    for i, book in enumerate(books):
        if i:
            time.sleep(1)
        matched += enrich_book(conn, book, key, args.isbn, args.dry_run)
    print(f"\n{matched}/{len(books)} books matched{' (dry run, nothing saved)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
