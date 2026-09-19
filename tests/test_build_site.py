import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_site  # noqa: E402
import curate  # noqa: E402
import ingest  # noqa: E402


class StreakTest(unittest.TestCase):
    def test_counts_the_longest_run_of_consecutive_days(self):
        days = {date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 11)}
        self.assertEqual(build_site.longest_streak(days), 3)

    def test_no_days_means_no_streak(self):
        self.assertEqual(build_site.longest_streak(set()), 0)


class DateFormatTest(unittest.TestCase):
    def test_long_format_includes_the_weekday(self):
        self.assertEqual(build_site.fmt_date_long("2026-09-18"), "Friday, Sep 18, 2026")

    def test_short_format_has_no_weekday(self):
        self.assertEqual(build_site.fmt_date("2026-09-18T10:00:00"), "Sep 18, 2026")


class CapitalizeFirstTest(unittest.TestCase):
    def test_capitalises_a_lowercase_start(self):
        self.assertEqual(build_site.capitalize_first("if the stock declines"), "If the stock declines")

    def test_skips_leading_punctuation(self):
        self.assertEqual(build_site.capitalize_first("(a strategy is a plan"), "(A strategy is a plan")

    def test_leaves_brand_style_words_and_already_capitalised_text_alone(self):
        self.assertEqual(build_site.capitalize_first("iPhone sales rose"), "iPhone sales rose")
        self.assertEqual(build_site.capitalize_first("Already fine"), "Already fine")

    def test_text_without_letters_is_unchanged(self):
        self.assertEqual(build_site.capitalize_first("1984"), "1984")


class HeatmapTest(unittest.TestCase):
    def test_grid_ends_on_today_and_counts_highlights_per_day(self):
        today = date(2026, 9, 19)  # a Saturday
        quotes = [{"day": "2026-09-19"}, {"day": "2026-09-19"}, {"day": "2026-09-18"}]
        heatmap = build_site.build_heatmap(quotes, today)
        last_week = heatmap["weeks"][-1]
        self.assertEqual(last_week[-1], {"date": "2026-09-19", "count": 2, "level": 1})
        self.assertEqual(heatmap["total"], 3)
        self.assertTrue(all(len(week) == 7 for week in heatmap["weeks"]))

    def test_future_days_in_the_current_week_are_blank(self):
        heatmap = build_site.build_heatmap([], date(2026, 9, 16))  # a Wednesday
        self.assertEqual([c is None for c in heatmap["weeks"][-1]], [False] * 4 + [True] * 3)


class BuildTest(unittest.TestCase):
    def test_generates_every_page_from_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, out = Path(tmp) / "c.db", Path(tmp) / "dist"
            conn = ingest.connect(db)
            ingest.merge(conn, [ingest.Clipping("A Book: Sub (Ann Author)", "highlight", "3", 10, 11, "2026-09-01T10:00:00", "Hello <b>world</b>")])
            conn.close()

            build_site.build(db, out, date(2026, 9, 19))

            self.assertTrue((out / "index.html").exists())
            self.assertTrue((out / "quotes" / "index.html").exists())
            self.assertTrue((out / "revise" / "index.html").exists())
            book_page = (out / "books" / "a-book" / "index.html").read_text()
            self.assertIn("Hello &lt;b&gt;world&lt;/b&gt;", book_page)  # user text is escaped
            self.assertIn('href="../../styles.css"', book_page)  # relative, so project pages work

    def test_hidden_clippings_are_left_out_and_a_book_with_nothing_visible_disappears(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, out = Path(tmp) / "c.db", Path(tmp) / "dist"
            conn = ingest.connect(db)
            ingest.merge(conn, [
                ingest.Clipping("Kept (A B)", "highlight", "1", 1, 2, "2026-09-01T10:00:00", "a complete thought."),
                ingest.Clipping("Kept (A B)", "highlight", "1", 5, 6, "2026-09-01T10:00:00", "and then it trails"),
                ingest.Clipping("Gone (C D)", "highlight", "1", 1, 2, "2026-09-01T10:00:00", "only a fragment of"),
            ])
            conn.execute("UPDATE clippings SET hidden_reason='incomplete' WHERE text IN ('and then it trails', 'only a fragment of')")
            conn.commit()
            conn.close()

            build_site.build(db, out, date(2026, 9, 19))

            self.assertNotIn("trails", (out / "books" / "kept" / "index.html").read_text())
            self.assertIn("A complete thought.", (out / "books" / "kept" / "index.html").read_text())
            self.assertFalse((out / "books" / "gone").exists())


class CurateTest(unittest.TestCase):
    def test_hide_and_restore_round_trip(self):
        conn = ingest.connect(Path(":memory:"))
        ingest.merge(conn, [ingest.Clipping("B (A B)", "highlight", "1", 1, 2, None, "text")])
        [(clipping_id,)] = conn.execute("SELECT id FROM clippings").fetchall()

        curate.set_hidden(conn, [clipping_id], "incomplete")
        self.assertEqual(len(curate.list_clippings(conn, "hidden", None)), 1)
        self.assertEqual(len(curate.list_clippings(conn, "visible", None)), 0)

        curate.set_hidden(conn, [clipping_id], None)
        self.assertEqual(len(curate.list_clippings(conn, "visible", None)), 1)


if __name__ == "__main__":
    unittest.main()
