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

    def test_changing_one_isbn_brings_the_other_along(self):
        # The edit form sends only the fields that were changed.
        b = db.create_book({"title": "Emma", "isbn13": "9780141439587"})
        b = db.update_book(b["id"], {"isbn13": "9780553380163"})
        self.assertEqual(b["isbn10"], "0553380168")
        b = db.update_book(b["id"], {"isbn10": "0141439580"})
        self.assertEqual(b["isbn13"], "9780141439587")
        b = db.update_book(b["id"], {"notes": "lent"})
        self.assertEqual(b["isbn13"], "9780141439587")


class NumberTests(LibraryCase):
    """The volume number is the point of the question in a shop, not a typo."""

    def setUp(self):
        super().setUp()
        for title, series, number in [("Saga, Volume 1", "Saga", "1"), ("Saga, Volume 2", "Saga", "2"),
                                      ("The Final Empire", "Mistborn", "1"), ("1984", "", ""),
                                      ("One Hundred Years of Solitude", "", "")]:
            db.create_book({"title": title, "authors": "V. Test", "series": series, "series_number": number})

    def test_a_volume_not_owned(self):
        for q in ("saga volume 3", "saga 3", "saga vol. 3", "saga volume three", "saga iii",
                  "mistborn 2", "1948"):
            self.assertEqual(self.titles(q), [], q)

    def test_a_volume_owned(self):
        for q in ("saga volume 2", "saga 2", "saga volume two", "saga ii", "sga volume 2"):
            self.assertEqual(self.titles(q), ["Saga, Volume 2"], q)
        self.assertEqual(self.titles("mistborn 1"), ["The Final Empire"])
        self.assertEqual(self.titles("1984"), ["1984"])
        self.assertEqual(self.titles("one hundred years of solitud"), ["One Hundred Years of Solitude"])

    def test_volume_1_is_not_volume_10(self):
        db.create_book({"title": "Bleach, Vol. 10", "authors": "Tite Kubo", "series": "Bleach", "series_number": "10"})
        self.assertEqual(self.titles("bleach vol 1"), [])
        self.assertEqual(self.titles("bleach 10"), ["Bleach, Vol. 10"])


class PagingTests(LibraryCase):
    def test_pages_add_up_to_every_book_once(self):
        ids = {db.create_book({"title": "Same", "authors": "Same"})["id"] for _ in range(7)}
        for sort in db.SORTS:
            pages = [db.list_books(sort=sort, limit=3, offset=o) for o in (0, 3, 6)]
            self.assertEqual([len(p) for p in pages], [3, 3, 1])
            self.assertEqual({b["id"] for p in pages for b in p}, ids, sort)


class NotesTests(LibraryCase):
    def setUp(self):
        super().setUp()
        db.create_book({"title": "1984", "authors": "George Orwell", "notes": "Ann also wants Brave New World"})

    def test_a_title_mentioned_in_notes_is_not_owned(self):
        self.assertEqual(self.titles("brave new world"), [])

    def test_notes_can_still_be_searched(self):
        self.assertEqual([b["title"] for b in db.search_notes("brave new world")], ["1984"])
        self.assertEqual(db.search_notes("george orwell"), [])


if __name__ == "__main__":
    unittest.main()
