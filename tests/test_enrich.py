import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import enrich  # noqa: E402


class SplitEditionTest(unittest.TestCase):
    def test_extracts_numeric_and_spelled_out_editions(self):
        self.assertEqual(enrich.split_edition("Learning Go, 2nd Edition"), ("Learning Go", 2))
        self.assertEqual(enrich.split_edition("Some Book Third Edition"), ("Some Book", 3))

    def test_no_edition(self):
        self.assertEqual(enrich.split_edition("Psycho-Cybernetics"), ("Psycho-Cybernetics", None))


class IsbnTest(unittest.TestCase):
    def test_converts_isbn10_to_isbn13(self):
        self.assertEqual(enrich.isbn10_to_13("0306406152"), "9780306406157")

    def test_prefers_isbn13_and_falls_back_to_isbn10(self):
        both = volume("T", "A", "2020", ids=[("ISBN_10", "0306406152"), ("ISBN_13", "9781111111111")])
        only10 = volume("T", "A", "2020", ids=[("ISBN_10", "0306406152")])
        self.assertEqual(enrich.volume_isbn(both), "9781111111111")
        self.assertEqual(enrich.volume_isbn(only10), "9780306406157")


class PickBestTest(unittest.TestCase):
    def test_exact_title_beats_a_newer_book_with_a_similar_title(self):
        book = {"title": "Psycho-Cybernetics", "author": "Maxwell Maltz"}
        original = volume("Psycho-Cybernetics", "Maxwell Maltz", "1969")
        sequel = volume("The New Psycho-Cybernetics", "Maxwell Maltz", "2026")

        match = enrich.pick_best(book, [sequel, original])

        self.assertIs(match.volume, original)
        self.assertEqual(match.basis, "exact")

    def test_rejects_a_book_by_someone_else(self):
        book = {"title": "Learning Go", "author": "Jon Bodner"}
        self.assertIsNone(enrich.pick_best(book, [volume("Learning Go", "Somebody Else", "2021")]))

    def test_main_title_matches_when_the_publisher_adds_a_subtitle(self):
        book = {"title": "Learning Go", "author": "Jon Bodner"}
        match = enrich.pick_best(book, [volume("Learning Go", "Jon Bodner", "2021", subtitle="An Idiomatic Approach")])
        self.assertEqual(match.basis, "exact")

    def test_second_edition_is_inferred_from_publication_order_when_unlabelled(self):
        book = {"title": "Learning Go, 2nd Edition", "author": "Jon Bodner"}
        first = volume("Learning Go", "Jon Bodner", "2021")
        second = volume("Learning Go", "Jon Bodner", "2024", ids=[("ISBN_13", "9782222222222")])

        match = enrich.pick_best(book, [first, second])

        self.assertIs(match.volume, second)
        self.assertEqual(match.basis, "inferred")

    def test_a_volume_that_states_the_edition_wins(self):
        book = {"title": "Some Guide, 2nd Edition", "author": "A Writer"}
        first = volume("Some Guide", "A Writer", "2018")
        second = volume("Some Guide", "A Writer", "2022", subtitle="Second Edition")
        self.assertEqual(enrich.pick_best(book, [first, second]).basis, "stated")

    def test_missing_edition_is_flagged_approximate_not_passed_off_as_correct(self):
        book = {"title": "Some Guide, 2nd Edition", "author": "A Writer"}
        match = enrich.pick_best(book, [volume("Some Guide", "A Writer", "2023")])
        self.assertEqual(match.basis, "approximate")

    def test_exam_versions_are_different_books(self):
        book = {"title": "AWS Cert Guide (SAA-C03), 2nd Edition", "author": "Mark Wilkins"}
        older = volume("AWS Cert Guide (SAA-C02)", "Mark Wilkins", "2021")
        current = volume("AWS Cert Guide (SAA-C03)", "Mark Wilkins", "2023")

        match = enrich.pick_best(book, [older, current])

        self.assertIs(match.volume, current)
        self.assertEqual(match.basis, "approximate")  # only one C03 edition exists in the data


class CoverFallbackTest(unittest.TestCase):
    def setUp(self):
        enrich.PAUSE = 0  # no politeness delay in tests

    def test_uses_the_matched_editions_cover_when_it_has_one(self):
        newer = volume("Guide", "A Writer", "2024", ids=[("ISBN_13", "9780000000024")])
        older = volume("Guide", "A Writer", "2020", ids=[("ISBN_13", "9780000000020")])
        match = enrich.Match(1.0, newer, "exact", [older])

        *_, used = enrich.fetch_best_cover(match, get=images_for("9780000000024", "9780000000020"))

        self.assertIs(used, newer)

    def test_falls_back_to_an_older_edition_when_the_matched_one_has_no_cover(self):
        newer = volume("Guide", "A Writer", "2024", ids=[("ISBN_13", "9780000000024")])
        older = volume("Guide", "A Writer", "2020", ids=[("ISBN_13", "9780000000020")])
        match = enrich.Match(1.0, newer, "exact", [older])

        data, ext, source, used = enrich.fetch_best_cover(match, get=images_for("9780000000020"))

        self.assertIs(used, older)
        self.assertEqual((ext, source), ("png", "openlibrary"))

    def test_closest_older_edition_is_tried_before_a_newer_one(self):
        chosen = volume("Guide", "A Writer", "2022")
        newer, older, oldest = (volume("Guide", "A Writer", y) for y in ("2025", "2021", "2015"))
        same_work = [(1.0, v) for v in (chosen, newer, older, oldest)]

        self.assertEqual(enrich.older_first(chosen, same_work), [older, oldest, newer])

    def test_returns_none_when_no_edition_has_a_cover(self):
        only = volume("Guide", "A Writer", "2020")
        self.assertIsNone(enrich.fetch_best_cover(enrich.Match(1.0, only, "exact", []), get=images_for()))

    def test_pick_best_offers_the_other_editions_as_alternates(self):
        book = {"title": "Learning Go, 2nd Edition", "author": "Jon Bodner"}
        first = volume("Learning Go", "Jon Bodner", "2021", ids=[("ISBN_13", "9781111111111")])
        second = volume("Learning Go", "Jon Bodner", "2024", ids=[("ISBN_13", "9782222222222")])

        match = enrich.pick_best(book, [first, second])

        self.assertEqual(match.alternates, [first])


class ImageTest(unittest.TestCase):
    def test_reads_png_dimensions(self):
        self.assertEqual(enrich.image_size(png(200, 300)), (200, 300))

    def test_rejects_non_images(self):
        self.assertIsNone(enrich.image_extension(b"<html>not found</html>"))


def images_for(*isbns):
    """A fake HTTP getter: only Open Library URLs for the given ISBNs return a real image."""
    cover = png(200, 300)
    return lambda url: cover if any(isbn in url for isbn in isbns) else None


def volume(title, author, date, subtitle=None, ids=(("ISBN_13", "9781234567897"),)):
    info = {
        "title": title,
        "authors": [author],
        "publishedDate": date,
        "industryIdentifiers": [{"type": t, "identifier": i} for t, i in ids],
        "imageLinks": {"thumbnail": "x"},
    }
    if subtitle:
        info["subtitle"] = subtitle
    return {"id": f"{title}-{date}", "volumeInfo": info}


def png(width, height):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


if __name__ == "__main__":
    unittest.main()
