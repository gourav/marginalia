import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ingest  # noqa: E402

BOOK = "Applying Domain-Driven Design and Patterns: With Examples in C# and .NET (Jimmy Nilsson)"


class SplitTitleTest(unittest.TestCase):
    def test_splits_title_subtitle_and_author(self):
        self.assertEqual(
            ingest.split_title(BOOK),
            ("Applying Domain-Driven Design and Patterns", "With Examples in C# and .NET", "Jimmy Nilsson"),
        )

    def test_only_the_trailing_parenthesis_is_the_author(self):
        title, _, author = ingest.split_title("AWS Certified (SAA-C03) Cert Guide, 2nd Edition (Mark Wilkins)")
        self.assertEqual((title, author), ("AWS Certified (SAA-C03) Cert Guide, 2nd Edition", "Mark Wilkins"))

    def test_flips_last_first_and_joins_multiple_authors(self):
        self.assertEqual(ingest.split_title("Make Your Own Neural Network (Rashid, Tariq)")[2], "Tariq Rashid")
        self.assertEqual(ingest.split_title("System Design on AWS (Jayanth Kumar;Mandeep Singh)")[2],
                         "Jayanth Kumar, Mandeep Singh")

    def test_title_without_author(self):
        self.assertEqual(ingest.split_title("Some Notebook"), ("Some Notebook", None, None))


class ParseTest(unittest.TestCase):
    def test_parses_a_highlight_and_strips_the_bom(self):
        raw = "﻿Book (A B)\n- Your Highlight on page 25 | Location 374-376 | Added on Friday, December 26, 2025 6:33:09 PM\n\nhello\n==========\n"
        [c] = ingest.parse_clippings(raw)
        self.assertEqual(
            (c.raw_title, c.kind, c.page, c.loc_start, c.loc_end, c.added_at, c.text),
            ("Book (A B)", "highlight", "25", 374, 376, "2025-12-26T18:33:09", "hello"),
        )

    def test_single_location_and_missing_page(self):
        raw = "Book (A B)\n- Your Highlight at location 99 | Added on Friday, December 26, 2025 6:33:09 PM\n\nx\n==========\n"
        [c] = ingest.parse_clippings(raw)
        self.assertEqual((c.page, c.loc_start, c.loc_end), (None, 99, 99))


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(ingest.SCHEMA)

    def test_longer_edit_replaces_shorter_one(self):
        ingest.merge(self.conn, [clip(928, 930, "performance problems are bad")])
        stats = ingest.merge(self.conn, [clip(928, 931, "performance problems are bad database code")])
        self.assertEqual((stats.added, stats.replaced), (1, 1))
        self.assertEqual(self.texts(), ["performance problems are bad database code"])

    def test_shorter_edit_is_skipped_when_longer_exists(self):
        ingest.merge(self.conn, [clip(928, 931, "performance problems are bad database code")])
        stats = ingest.merge(self.conn, [clip(928, 930, "performance problems are bad")])
        self.assertEqual((stats.added, stats.skipped), (0, 1))
        self.assertEqual(len(self.texts()), 1)

    def test_reingesting_the_same_export_changes_nothing(self):
        export = [clip(1, 2, "short"), clip(1, 3, "short and longer"), clip(10, 11, "other")]
        ingest.merge(self.conn, export)
        before = self.texts()
        ingest.merge(self.conn, export)
        self.assertEqual(self.texts(), before)

    def test_adjacent_but_different_highlights_are_both_kept(self):
        ingest.merge(self.conn, [clip(995, 996, "avoid optimizations"), clip(996, 998, "decent design is enough")])
        self.assertEqual(len(self.texts()), 2)

    def test_history_survives_when_export_no_longer_contains_it(self):
        ingest.merge(self.conn, [clip(1, 2, "old")])
        ingest.merge(self.conn, [clip(50, 51, "new")])
        self.assertEqual(sorted(self.texts()), ["new", "old"])

    def test_bookmarks_and_empty_entries_are_ignored(self):
        stats = ingest.merge(self.conn, [clip(1, 1, "", kind="bookmark"), clip(2, 2, "")])
        self.assertEqual((stats.added, stats.ignored), (0, 2))

    def test_hidden_clipping_stays_hidden_when_the_same_export_is_ingested_again(self):
        export = [clip(1, 2, "a dangling fragment")]
        ingest.merge(self.conn, export)
        self.conn.execute("UPDATE clippings SET hidden_reason = 'incomplete'")

        stats = ingest.merge(self.conn, export)

        self.assertEqual((stats.added, stats.skipped), (0, 1))
        self.assertEqual(self.conn.execute("SELECT hidden_reason FROM clippings").fetchall(), [("incomplete",)])

    def test_completed_highlight_replaces_a_hidden_fragment_and_is_visible(self):
        ingest.merge(self.conn, [clip(1, 2, "a dangling fragment")])
        self.conn.execute("UPDATE clippings SET hidden_reason = 'incomplete'")

        ingest.merge(self.conn, [clip(1, 3, "a dangling fragment, now completed.")])

        self.assertEqual(self.conn.execute("SELECT text, hidden_reason FROM clippings").fetchall(),
                         [("a dangling fragment, now completed.", None)])

    def test_connect_adds_hidden_reason_to_a_database_created_before_curation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            old = sqlite3.connect(path)
            old.executescript(OLD_SCHEMA)
            old.close()

            conn = ingest.connect(path)

            self.assertIn("hidden_reason", [row[1] for row in conn.execute("PRAGMA table_info(clippings)")])

    def texts(self):
        return [t for (t,) in self.conn.execute("SELECT text FROM clippings ORDER BY loc_start")]


OLD_SCHEMA = """
CREATE TABLE books (id INTEGER PRIMARY KEY, raw_title TEXT NOT NULL UNIQUE, title TEXT NOT NULL, subtitle TEXT, author TEXT);
CREATE TABLE clippings (id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL, kind TEXT NOT NULL, page TEXT,
                        loc_start INTEGER, loc_end INTEGER, added_at TEXT, text TEXT NOT NULL);
"""


def clip(start, end, text, kind="highlight"):
    return ingest.Clipping(BOOK, kind, "1", start, end, "2026-01-01T00:00:00", text)


if __name__ == "__main__":
    unittest.main()
