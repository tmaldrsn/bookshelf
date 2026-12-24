"""Import files come from Excel, Goodreads and by hand. Nothing may be dropped or changed without a word."""

import asyncio
import contextlib
import io
import unittest
from unittest import mock

from app import db, importer, lookup, main
from tests.test_search import LibraryCase


def run(rows, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return asyncio.run(importer.import_rows(rows, enrich=False, **{"dry_run": False, **kw}))


def export() -> bytes:
    async def body():
        return b"".join([c if isinstance(c, bytes) else c.encode() async for c in main.export_csv().body_iterator])
    return asyncio.run(body())


class IsbnTests(LibraryCase):
    def test_isbns_damaged_by_excel_do_not_merge_different_books(self):
        rows = importer.parse_rows("title,authors,isbn13\nEmma,Austen,9.78014E+12\nDracula,Stoker,9.78014E+12\n", False)
        stats = run(rows)
        self.assertEqual((stats["added"], stats["skipped"]), (2, 0))
        self.assertEqual({b["isbn13"] for b in db.list_books()}, {""})
        self.assertEqual(db.count_missing_isbn(), 2)
        self.assertEqual(len(stats["warnings"]), 2)
        self.assertIn("9.78014E+12", stats["warnings"][0])

    def test_good_isbns_are_kept(self):
        rows = importer.parse_rows('title,isbn\nA,978-0-14-143958-7\nB,"=""0553380168"""\n', False)
        self.assertEqual(run(rows)["warnings"], [])
        self.assertEqual({b["isbn13"] for b in db.list_books()}, {"9780141439587", "9780553380163"})


class OutputTests(LibraryCase):
    def test_titles_the_console_cannot_show(self):
        for encoding in ("ascii", "cp1252"):
            out = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
            with contextlib.redirect_stdout(out):
                rows = [{"title": f"Zafón 村上 {encoding}"}, {"title": f"Plain {encoding}"}, {"title": f"Zafón 村上 {encoding}"}]
                stats = asyncio.run(importer.import_rows(rows, enrich=False, dry_run=False))
            self.assertEqual((stats["added"], stats["skipped"]), (2, 1))


class ColumnTests(LibraryCase):
    GOODREADS = 'Title,Author,ISBN,My Rating,Date Read,Exclusive Shelf\nRayuela,Cortázar,"=""""",5,,to-read\n'

    def test_unknown_columns_are_named(self):
        self.assertEqual(importer.unused_columns(self.GOODREADS, False), ["My Rating", "Exclusive Shelf"])
        self.assertEqual(importer.unused_columns('[{"title": "A", "colour": "red"}, {"title": "B", "shop": 1}]', True),
                         ["colour", "shop"])
        self.assertEqual(importer.unused_columns("id,title,created_at,confidence\n1,A,2024-01-01,high\n", False), [])

    def test_a_day_without_a_time_stays_that_day_everywhere(self):
        row = importer.parse_rows("title,date added\nA,2022/11/02\n", False)[0]
        self.assertEqual(row["created_at"], "2022-11-02 12:00:00")

    def test_an_empty_isbn_is_not_a_wrong_one(self):
        stats = run(importer.parse_rows(self.GOODREADS, False))
        self.assertEqual((stats["added"], stats["warnings"]), (1, []))
        self.assertEqual(db.count_missing_isbn(), 1)


class OddValueTests(LibraryCase):
    def test_json_with_unexpected_kinds_of_values(self):
        rows = importer.parse_rows('[{"title": ["A", 1], "authors": [{"name": "X"}, "Y", null], "tags": [2020, "b"],'
                                   ' "notes": {"a": 1}, "copies": [2]}]', True)
        self.assertEqual(run(rows)["added"], 1)
        book = db.list_books()[0]
        self.assertEqual((book["title"], book["authors"], book["tags"]), ("A, 1", "X, Y", ["2020", "b"]))

    def test_a_file_in_an_unknown_encoding_is_mentioned(self):
        self.assertEqual(importer.encoding_note("title\nZoë\n".encode()), "")
        self.assertEqual(importer.encoding_note("title\nZoë\n".encode("utf-16")), "")
        self.assertIn("accents", importer.encoding_note("title\nŻółw\n".encode("cp1250")))


class TwiceTests(LibraryCase):
    def test_two_imports_of_the_same_file_at_once(self):
        async def slow_cover(url):
            await asyncio.sleep(0.001)
            return ""

        async def both():
            files = [[{"title": f"Book {i}", "cover_url": "http://covers/x.jpg"} for i in range(8)] for _ in range(2)]
            return await asyncio.gather(*(importer.import_rows(f, enrich=False, dry_run=False) for f in files))

        with mock.patch.object(lookup, "download_cover", slow_cover), contextlib.redirect_stdout(io.StringIO()):
            first, second = asyncio.run(both())
        self.assertEqual(db.count_books(), 8)
        self.assertEqual((first["added"] + second["added"], first["skipped"] + second["skipped"]), (8, 8))


class BrokenFileTests(unittest.TestCase):
    def test_a_quote_that_is_never_closed(self):
        with self.assertRaisesRegex(ValueError, 'quote'):
            importer.parse_rows('title,authors\nGood,A\n"Never closed,B\nLost,C\n', False)

    def test_quotes_that_are_fine(self):
        rows = importer.parse_rows('title,notes\n"A ""great"" one","two\nlines"\nThe "other",x\n"So" so,y\n', False)
        self.assertEqual([r["title"] for r in rows], ['A "great" one', 'The "other"', "So so"])


class EncodingTests(unittest.TestCase):
    def test_accents_survive_every_way_excel_saves(self):
        text = "title,authors\nCafé Müller,José\n"
        for enc in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            rows = importer.parse_rows(importer.decode(text.encode(enc)), False)
            self.assertEqual(rows, [{"title": "Café Müller", "authors": "José"}], enc)


class ValueTests(LibraryCase):
    def test_preview_counts_what_the_import_adds(self):
        rows = [{"title": "Emma", "authors": "Jane Austen", "isbn13": "9780141439587"},
                {"title": "Emma", "authors": "Jane Austen"}, {"title": "emma", "authors": "Austen"},
                {"title": "Emma", "authors": "Jane Austen", "isbn13": "9780553380163"},
                {"title": "Dune"}, {"title": "Dune"}, {"title": "Dune Messiah"}]
        preview = run([dict(r) for r in rows], dry_run=True)
        self.assertEqual(db.count_books(), 0)
        self.assertEqual(preview, run(rows))

    def test_book_owned_without_isbn_is_a_duplicate_of_the_same_book_with_one(self):
        run([{"title": "Persuasion", "authors": "Jane Austen"},
             {"title": "Emma", "authors": "Jane Austen", "isbn13": "9780141439587"}])
        stats = run([{"title": "Persuasion", "authors": "Jane Austen", "isbn13": "9780141439686"},
                     {"title": "Emma", "authors": "Jane Austen", "isbn13": "9780553380163"}])
        self.assertEqual((stats["added"], stats["skipped"]), (1, 1))  # the other Emma is another edition

    def test_export_and_import_keep_the_added_date_and_accents(self):
        run([{"title": "Cien años de soledad", "created_at": "2024-03-05 21:10:11"}, {"title": "New"}])
        data = export()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))  # without this mark Excel breaks the accents
        for b in db.list_books():
            db.delete_book(b["id"])
        run(importer.parse_rows(importer.decode(data), False))
        self.assertEqual([(b["title"], b["created_at"][:10]) for b in db.list_books()][-1],
                         ("Cien años de soledad", "2024-03-05"))

    def test_counts_and_pages(self):
        for raw, want in (("2.0", 2), ("3", 3), (4, 4), ("0", None), ("-5", None), ("two", None)):
            self.assertEqual(importer.normalize_row({"title": "A", "copies": raw}).get("copies"), want, raw)

    def test_read_dates(self):
        for raw, want in (("2025-12-24", "2025-12-24"), ("2021/05/03", "2021-05-03"), ("12/24/2025", "2025-12-24"),
                          ("24.12.2025", "2025-12-24"), ("2025-12-24 10:00:00", "2025-12-24")):
            self.assertEqual(importer.normalize_row({"title": "A", "read_at": raw})["read_at"], want, raw)
        for raw in ("last summer", "03/04/2025"):  # the second could be March or April
            row = importer.normalize_row({"title": "A", "read_at": raw, "notes": "Gift"})
            self.assertNotIn("read_at", row)
            self.assertEqual(row["notes"], f"Gift\nRead: {raw}")

    def test_other_separators_and_plain_numbers(self):
        for sep in ";\t":
            self.assertEqual(importer.parse_rows(f"title{sep}authors\nA, B{sep}C\n", False),
                             [{"title": "A, B", "authors": "C"}])
        self.assertEqual(importer.parse_rows('[{"title": 1984, "isbn": 9780141439587}]', True),
                         [{"title": "1984", "isbn13": "9780141439587"}])


if __name__ == "__main__":
    unittest.main()
