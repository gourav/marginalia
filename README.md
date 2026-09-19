# Marginalia

A reading dashboard generated from your Kindle highlights.

```
My Clippings.txt ──ingest.py──▶ data/clippings.db ──GitHub Action──▶ static site (GitHub Pages)
                                 (source of truth)    build_site.py + Tailwind
```

The SQLite database is the single source of truth and lives in git. The site is never
edited by hand: every push rebuilds it from the database.

## Adding new highlights

1. Plug in your Kindle and copy `documents/My Clippings.txt`.
2. Merge it into the database:
   ```bash
   python3 scripts/ingest.py "/path/to/My Clippings.txt"
   ```
3. Commit and push `data/clippings.db`. The Action redeploys the site.

Ingest is safe to repeat. New highlights are added, repeats are skipped, and when Kindle
saved several edits of the same highlight the longest one wins. Nothing is ever deleted
because it is missing from the file, so you can clear your Kindle without losing history.

## Covers and ISBNs

After ingesting, look up each new book's ISBN and cover image (Google Books to identify the
edition, Open Library for the image, Google as fallback):

```bash
echo 'GOOGLE_BOOKS_API_KEY=...' > .env      # free key; .env is gitignored
python3 scripts/enrich.py --dry-run           # preview the matches first
python3 scripts/enrich.py                     # download covers for books that lack one
python3 scripts/enrich.py --book "Learning Go" --isbn <ISBN-13>   # pin an edition by hand
```

Images land in `static/covers/` and are committed, so the deployed site never calls either
service and the GitHub Action needs no key. Kindle exports contain no ISBN, so matching uses
title + author + edition ("2nd Edition"). Each match reports how sure it is: an edition that
is only *inferred* from publication order should be double-checked, and if the wanted edition
cannot be found the closest cover is used but **no ISBN is saved**. Books without a cover get
a generated one.

## Curating (hiding incomplete highlights)

Kindle records accidental half-highlights ("resources. Each EC2 instance can have a single…").
After each ingest, review what is new and hide what is unusable:

```bash
python3 scripts/curate.py list --book "Understanding"        # ids + text of visible clippings
python3 scripts/curate.py hide 5 6 9 --reason incomplete     # gone from the site, kept in the db
python3 scripts/curate.py list --hidden                      # audit what was hidden and why
python3 scripts/curate.py restore 9                          # bring one back
```

Hidden clippings are *not* deleted: ingest treats them as already present, so feeding the
same `My Clippings.txt` again will not resurrect them. If you later extend the highlight on
the Kindle, the longer version replaces the hidden fragment and shows up normally. A book
whose clippings are all hidden disappears from the site until it has a visible one.

For display only, the first letter of each quote is capitalised (the database keeps the
original text).

## What the site contains

| Page | What it does |
|---|---|
| **Home** (`/`) | Quote of the day, stats, a reading-rhythm heatmap, recent highlights |
| **Library** (`/library/`) | Every book on a shelf of real covers |
| **Book** (`/books/<slug>/`) | Every highlight from one book, in reading order |
| **Quotes** (`/quotes/`) | All highlights with live search and a book filter |
| **Revise** (`/revise/`) | Random flashcard-style review; optionally hide the source until you reveal it. Keys: ← → space s |

Pages are plain HTML. `static/app.js` only adds search, shuffle and the theme toggle.

## One-time GitHub setup

1. Push this folder to a GitHub repository (branch `main`).
2. **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Push any change, or run the *Build and deploy site* workflow manually.

All links are relative, so the site works at `https://<user>.github.io/<repo>/` without configuration.

> **Heads up:** Pages sites are public, and so is every highlight in the database. If a
> repository is private, the site is still public unless your plan supports private Pages.

## Local development

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
npm install
npm run build        # -> dist/
npm run serve        # http://localhost:8000
python -m unittest discover -s tests
```

Site name and tagline: `site.toml`. Colours and fonts: `src/input.css` (`@theme`).
Text is set in Literata (open source, self-hosted in `static/fonts/`); the font stack tries
Kindle's Bookerly first, so readers who have it installed see that instead. Bookerly itself is
Amazon-licensed and cannot be bundled.
Cover colours are assigned per book in `scripts/build_site.py` (`COVERS`).

## Layout

```
data/clippings.db        SQLite database (books, clippings)
scripts/ingest.py        My Clippings.txt -> database
scripts/enrich.py        book title + author -> ISBN + cover image
scripts/curate.py        hide / restore individual highlights
scripts/build_site.py    database -> dist/*.html
templates/               Jinja templates styled with Tailwind
src/input.css            Tailwind entry point and theme
static/                  app.js, favicon, fonts/, covers/ (copied as-is)
.github/workflows/       build + deploy to GitHub Pages
```
