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
        for q in ("saga volume 2", "saga 2", "saga volume two", "saga ii", "sagga volume 2"):
            self.assertEqual(self.titles(q), ["Saga, Volume 2"], q)
        self.assertEqual(self.titles("mistborn 1"), ["The Final Empire"])
        self.assertEqual([b["close"] for q in ("saga volume two", "mistborn 1") for b in db.search(q)], [False, False])
        self.assertEqual(self.titles("1984"), ["1984"])
        self.assertEqual(self.titles("one hundred years of solitud"), ["One Hundred Years of Solitude"])

    def test_volume_1_is_not_volume_10(self):
        db.create_book({"title": "Bleach, Vol. 10", "authors": "Tite Kubo", "series": "Bleach", "series_number": "10"})
        self.assertEqual(self.titles("bleach vol 1"), [])
        self.assertEqual(self.titles("bleach 10"), ["Bleach, Vol. 10"])


class LookalikeTests(LibraryCase):
    """A typo is a mistyped word. Another word is another book."""

    LIBRARY = """The Name of the Rose|Umberto Eco
The Last Battle|C.S. Lewis
Gone with the Wind|Margaret Mitchell
The Secret Garden|Frances Hodgson Burnett
American Psycho|Bret Easton Ellis
The Night Manager|John le Carré
A Storm of Swords|George R.R. Martin
The River|Peter Heller
Ordinary People|Diana Evans
The Testament|John Grisham
The Lost Kingdom|Matthew Kirby
The Tower|Simon Clark
The Fifth Elephant|Terry Pratchett
The Left Hand of Darkness|Ursula K. Le Guin
A Wizard of Earthsea|Ursula K. Le Guin
Twilight|Stephenie Meyer
The Girl on the Train|Paula Hawkins
The Handmaid's Tale|Margaret Atwood
Good Omens|Neil Gaiman, Terry Pratchett
The Hobbit|J.R.R. Tolkien
Dune|Frank Herbert
Spider-Man: Blue|Jeph Loeb
World War II|John Keegan"""

    def setUp(self):
        super().setUp()
        for line in self.LIBRARY.splitlines():
            title, authors = line.split("|")
            db.create_book({"title": title, "authors": authors})

    def test_another_book_with_a_similar_title(self):
        for q in """the name of the wind|the last wish|gone girl|the secret history|american gods|the night circus
a storm of spears|the giver|normal people|the last kingdom|the power|the fifth season|the shadow of the wind
the right hand of darkness|a wizard of oz|the twilight zone|the girl with the dragon tattoo|the winter's tale
the last battleground|the secret keeper|the light of darkness|the girl on the bridge|the tale of two cities
the name of the game|the last train|the river king|ordinary men|the fifth child|dune messiah|good omens 2
world war i|the god|by the""".replace("\n", "|").split("|"):
            self.assertEqual(self.titles(q), [], q)

    def test_an_owned_book_with_a_typo(self):
        for q, title in (line.split("|") for line in """teh name of the rose|The Name of the Rose
the naem of the rose|The Name of the Rose
umberto ecco|The Name of the Rose
gone with teh wind|Gone with the Wind
gone with the wind mitchel|Gone with the Wind
secret gardn|The Secret Garden
the secret garden by burnet|The Secret Garden
american phsyco|American Psycho
night manager le carre|The Night Manager
john lecarre|The Night Manager
storm of sword|A Storm of Swords
the testment grisham|The Testament
left hand of darknes|The Left Hand of Darkness
leguin earthsea|A Wizard of Earthsea
wizard of earth sea|A Wizard of Earthsea
twilight by stephanie meyer|Twilight
girl on the train hawkins|The Girl on the Train
handmaids tale|The Handmaid's Tale
the handmaid's tale by margaret atwood|The Handmaid's Tale
handmades tale|The Handmaid's Tale
ordinary peple|Ordinary People
good omens by terry pratchett|Good Omens
goodomens|Good Omens
hobit|The Hobbit
hobit tolkien|The Hobbit
hobbit tolkein|The Hobbit
duna|Dune
dune by frank herbert|Dune
spiderman blue|Spider-Man: Blue
spider man blue|Spider-Man: Blue
world war 2|World War II""".splitlines()):
            self.assertEqual(self.titles(q), [title], q)


class WhereItMatchesTests(LibraryCase):
    """Tags, publisher, edition and the author's name are found too, but they don't mean owning a book called that."""

    def setUp(self):
        super().setUp()
        for title, authors, tags, publisher, edition, series in (
                ("The Hobbit", "J.R.R. Tolkien", "fantasy, gift", "HarperCollins", "", ""),
                ("The Shining", "Stephen King", "horror", "Anchor", "", ""),
                ("A Storm of Swords", "George R.R. Martin", "fantasy", "Bantam", "", "A Song of Ice and Fire"),
                ("Emma", "Jane Austen", "classic, romance", "Penguin Classics", "Signed by the translator", "")):
            db.create_book({"title": title, "authors": authors, "tags": tags, "publisher": publisher,
                            "edition": edition, "series": series})

    def test_not_a_book_called_that(self):
        for q in ("the gift", "the king", "the martian", "the penguin", "the translator", "a classic", "gift",
                  "signed", "classic romance"):
            self.assertEqual(self.titles(q), [], q)
        self.assertEqual([b["title"] for b in db.search_elsewhere("the gift")], ["The Hobbit"])
        self.assertEqual([b["title"] for b in db.search_elsewhere("signed")], ["Emma"])

    def test_title_series_or_author(self):
        for q, title in (("king", "The Shining"), ("stephen king", "The Shining"), ("by stephen king", "The Shining"),
                         ("the shining king", "The Shining"), ("emma signed", "Emma"), ("hobbit harpercollins", "The Hobbit"),
                         ("song of ice", "A Storm of Swords"), ("the hob", "The Hobbit"), ("austen emma penguin", "Emma")):
            self.assertEqual(self.titles(q), [title], q)

    def test_a_near_match_is_marked_as_one(self):
        def close(q):
            return [(b["title"], b["close"]) for b in db.search(q)]
        self.assertEqual(close("hobit"), [("The Hobbit", True)])
        self.assertEqual(close("tolkein"), [("The Hobbit", True)])
        self.assertEqual(close("martian"), [("A Storm of Swords", True)])
        for q in ("hobbit", "the hobbit by tolkien", "thehobbit", "J. R. R. Tolkien"):
            self.assertEqual(close(q), [("The Hobbit", False)], q)


class PagingTests(LibraryCase):
    def test_pages_add_up_to_every_book_once(self):
        ids = {db.create_book({"title": "Same", "authors": "Same"})["id"] for _ in range(7)}
        for sort in db.SORTS:
            pages = [db.list_books(sort=sort, limit=3, offset=o) for o in (0, 3, 6)]
            self.assertEqual([len(p) for p in pages], [3, 3, 1])
            self.assertEqual({b["id"] for p in pages for b in p}, ids, sort)


class NumberingTests(LibraryCase):
    def test_a_deleted_books_number_is_not_given_to_another(self):
        # A page still open on another phone would act on the wrong book.
        first = db.create_book({"title": "Wrong edition"})["id"]
        db.delete_book(first)
        second = db.create_book({"title": "Right edition"})["id"]
        self.assertNotEqual(first, second)
        third = db.create_book({"title": "Next"})["id"]
        db.delete_book(second)
        db.delete_book(third)
        self.assertNotIn(db.create_book({"title": "Last"})["id"], (first, second, third))


class TagTests(LibraryCase):
    def test_a_tag_is_not_a_pattern(self):
        db.create_book({"title": "A", "tags": "sci_fi, 100%"})
        db.create_book({"title": "B", "tags": "sci-fi, 1000"})
        for tag in ("sci_fi", "100%", "100% "):
            self.assertEqual([b["title"] for b in db.list_books(tag=tag)], ["A"], tag)


class NotesTests(LibraryCase):
    def setUp(self):
        super().setUp()
        db.create_book({"title": "1984", "authors": "George Orwell", "notes": "Ann also wants Brave New World"})

    def test_a_title_mentioned_in_notes_is_not_owned(self):
        self.assertEqual(self.titles("brave new world"), [])

    def test_notes_can_still_be_searched(self):
        self.assertEqual([b["title"] for b in db.search_elsewhere("brave new world")], ["1984"])
        self.assertEqual(db.search_elsewhere("huxley"), [])


if __name__ == "__main__":
    unittest.main()
