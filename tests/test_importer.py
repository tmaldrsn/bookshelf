"""Import files come from Excel, Goodreads and by hand. Nothing may be dropped or changed without a word."""

import asyncio
import contextlib
import io
import unittest

from app import db, importer
from tests.test_search import LibraryCase


def run(rows, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return asyncio.run(importer.import_rows(rows, enrich=False, **{"dry_run": False, **kw}))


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


class EncodingTests(unittest.TestCase):
    def test_accents_survive_every_way_excel_saves(self):
        text = "title,authors\nCafé Müller,José\n"
        for enc in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            rows = importer.parse_rows(importer.decode(text.encode(enc)), False)
            self.assertEqual(rows, [{"title": "Café Müller", "authors": "José"}], enc)


if __name__ == "__main__":
    unittest.main()
