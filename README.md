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
| **Library** (`/`) | Quote of the day, stats, a reading-rhythm heatmap, a shelf of generated covers, recent highlights |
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
Cover colours are assigned per book in `scripts/build_site.py` (`COVERS`).

## Layout

```
data/clippings.db        SQLite database (books, clippings)
scripts/ingest.py        My Clippings.txt -> database
scripts/build_site.py    database -> dist/*.html
templates/               Jinja templates styled with Tailwind
src/input.css            Tailwind entry point and theme
static/                  app.js, favicon (copied as-is)
.github/workflows/       build + deploy to GitHub Pages
```
