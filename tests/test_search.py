"""Search answers "do we own this?", so a wrong yes is worse than a missing match."""

import tempfile
import unittest
from pathlib import Path

from app import db, importer, lookup


class LibraryCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = db.DATA_DIR, db.COVERS_DIR, db.DB_PATH
        self.addCleanup(lambda: (setattr(db, "DATA_DIR", old[0]), setattr(db, "COVERS_DIR", old[1]),
                                 setattr(db, "DB_PATH", old[2])))
        db.DATA_DIR = Path(tmp.name)
        db.COVERS_DIR = db.DATA_DIR / "covers"
        db.DB_PATH = db.DATA_DIR / "bookshelf.db"
        db.init()

    def titles(self, q, **kw):
        return [b["title"] for b in db.search(q, **kw)]


class EditionTests(LibraryCase):
    def test_isbn10_of_another_edition_is_not_owned(self):
        # Saved by an older autofill: the two numbers belong to different editions.
        db.create_book({"title": "Dune", "authors": "Frank Herbert",
                        "isbn13": "9781402523809", "isbn10": "057501864X"})
        hit = db.match_for_scan("Dune", "Frank Herbert", "9780575018648", "")
        self.assertEqual(hit["exact"], [])
        self.assertEqual([b["title"] for b in hit["other_editions"]], ["Dune"])
        self.assertEqual(self.titles("9780575018648"), [])
        self.assertEqual(self.titles("057501864X"), [])
        self.assertEqual(self.titles("9781402523809"), ["Dune"])

    def test_autofill_takes_both_isbns_from_one_edition(self):
        b = lookup._from_openlibrary({"title": "Dune", "isbn": ["057501864X", "9781402523809"]})
        self.assertEqual((b["isbn13"], b["isbn10"]), ("9781402523809", "1402523807"))

    def test_importer_does_not_skip_the_other_edition(self):
        db.create_book({"title": "Dune", "authors": "Frank Herbert",
                        "isbn13": "9781402523809", "isbn10": "057501864X"})
        self.assertEqual(importer._dupes({"title": "Dune", "isbn13": "9780575018648"}), [])


if __name__ == "__main__":
    unittest.main()
