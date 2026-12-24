"""Is it the same book? Import must not drop a different one, scanning must not overlook one that could be it."""

import asyncio
import contextlib
import io
import unittest

from app import db, importer
from tests.test_search import LibraryCase


class TitleTests(unittest.TestCase):
    def check(self, level, pairs):
        for a, b in pairs:
            self.assertEqual(db.same_title(a, b), level, (a, b))
            self.assertEqual(db.same_title(b, a), level, (b, a))

    def test_same(self):
        self.check(db.SAME, [
            ("The Hobbit", "the hobbit"), ("The Hobbit", "Hobbit"), ("Lord of the Rings, The", "The Lord of the Rings"),
            ("Cien años de soledad", "Cien Anos de Soledad"), ("Saga, Vol. 1", "Saga (Volume 1)"),
            ("Eats, Shoots & Leaves", "Eats Shoots and Leaves"), ("Spider-Man: Blue", "Spiderman: Blue"),
            ("Dune: Deluxe Edition", "Dune (Deluxe Edition)"), ("1984", "1984"), ("???", "???"),
            ("The Girl with the Dragon Tattoo (Millennium #1)", "The Girl with the Dragon Tattoo"),
            ("The Final Empire (Mistborn, #1)", "The Final Empire"),
        ])

    def test_another_edition_or_a_typo(self):
        self.check(db.EDITION, [
            ("Dune", "Dune: Deluxe Edition"), ("Fahrenheit 451", "Fahrenheit 451: 60th Anniversary Edition"),
            ("Clean Code", "Clean Code (2nd Edition)"), ("Persuasion", "Persuaslon"), ("Beloved", "Beloved: A Novel"), ("Dune", "Dune (Movie Tie-In)"),
        ])

    def test_could_be(self):
        self.check(db.MAYBE, [
            ("Mistborn: The Final Empire", "The Final Empire"), ("The Hobbit", "The Hobbit, or There and Back Again"),
            ("Dune", "Dune (Dune Chronicles, Book 1)"), ("Poems", "Poems: New Year"), ("Mistborn", "Mistborn: The Well of Ascension"),
            ("Saga (Saga, #2)", "Saga"), ("The Sandman (Vol #2)", "The Sandman"),
        ])

    def test_another_book(self):
        self.check(db.OTHER, [
            ("Mistborn: The Final Empire", "Mistborn: The Well of Ascension"), ("Dune", "Dune Messiah"),
            ("The Sandman (Volume 1)", "The Sandman (Volume 2)"), ("Attack on Titan 1", "Attack on Titan 12"),
            ("The Lord of the Rings - The Two Towers", "The Lord of the Rings - The Fellowship of the Ring"),
            ("National Geographic Traveler: France", "National Geographic Traveler: Greece"), ("Henry IV", "Henry V"),
            ("Saga: Volume One", "Saga: Volume Two"), ("Saga (Saga, #1)", "Saga (Saga, #2)"),
            ("Sandman (Vol #1)", "Sandman (Vol #2)"), ("Saga (Image Comics, #1)", "Saga (Image Comics, #2)"), ("Foundation", "Foundation and Empire"), ("???", "!!!"),
            ("Harry Potter and the Chamber of Secrets", "Harry Potter and the Goblet of Fire"), ("1984", "1985"),
        ])


class LibraryTests(LibraryCase):
    def scan(self, title, authors, isbn="9780765316882"):
        hit = db.match_for_scan(title, authors, isbn, "")
        return {k: [b["title"] for b in hit[k]] for k in ("candidates", "other_editions", "similar")}

    def test_scan_finds_an_owned_book_written_differently(self):
        db.create_book({"title": "Cien años de soledad", "authors": "Gabriel Garcia Marquez"})
        db.create_book({"title": "Mistborn: The Final Empire", "authors": "Sanderson, Brandon"})
        db.create_book({"title": "The Sandman, Vol. 1", "authors": "Neil Gaiman"})
        for title, authors, own in [
            ("Cien años de soledad", "Gabriel García Márquez", "Cien años de soledad"),
            ("The Final Empire", "Brandon Sanderson", "Mistborn: The Final Empire"),
            ("The Sandman Volume 1", "Neil Gaiman, Sam Kieth, Mike Dringenberg", "The Sandman, Vol. 1"),
        ]:
            self.assertEqual(self.scan(title, authors)["candidates"], [own], title)
        self.assertEqual(self.scan("The Well of Ascension", "Brandon Sanderson")["candidates"], [])

    def test_scan_mentions_the_same_title_by_another_author(self):
        # Online records can name an editor or a translator.
        db.create_book({"title": "Emma", "authors": "Jane Austin"})
        db.create_book({"title": "Pride and Prejudice", "authors": "Jane Austen", "isbn13": "9780141439518"})
        db.create_book({"title": "Mistborn: The Final Empire", "authors": "Brandon Sanderson"})
        self.assertEqual(self.scan("Emma", "Fiona Stafford"),
                         {"candidates": ["Emma"], "other_editions": [], "similar": []})
        self.assertEqual(self.scan("Pride And Prejudice", "Claire Lamont"),
                         {"candidates": [], "other_editions": [], "similar": ["Pride and Prejudice"]})
        self.assertEqual(self.scan("The Final Empire", "Somebody Else")["candidates"], [])

    def test_only_the_same_book_is_called_another_edition(self):
        db.create_book({"title": "Dune", "authors": "Frank Herbert", "isbn13": "9780441172719"})
        self.assertEqual(self.scan("Dune: Deluxe Edition", "Frank Herbert"),
                         {"candidates": [], "other_editions": ["Dune"], "similar": []})
        self.assertEqual(self.scan("Dune: House Atreides", "Brian Herbert, Kevin J. Anderson"),
                         {"candidates": [], "other_editions": [], "similar": ["Dune"]})

    def test_a_long_series_is_searched_to_the_end(self):
        for i in range(30):
            db.create_book({"title": f"Star Wars: Story {i}x", "authors": "T. Zahn"})
        self.assertEqual(self.scan("Star Wars: Story 29x", "T. Zahn")["candidates"], ["Star Wars: Story 29x"])

    def import_(self, *rows):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(importer.import_rows([dict(r) for r in rows], enrich=False, dry_run=False))

    def test_import_keeps_every_volume(self):
        rows = [{"title": t, "authors": "A. Author"} for t in (
            "Mistborn: The Final Empire", "Mistborn: The Well of Ascension", "Sandman (Volume 1)", "Sandman (Volume 2)",
            "Rings - The Fellowship", "Rings - The Two Towers", "Saga, Vol. 1", "Saga, Vol. 2")]
        self.assertEqual((s := self.import_(*rows))["added"], 8)
        self.assertEqual(s["warnings"], [])
        self.assertEqual(self.import_(*rows)["added"], 0)

    def test_the_subtitle_can_be_what_tells_books_apart(self):
        rows = [{"title": t, "subtitle": s, "authors": "A. Author"} for t, s in (
            ("Mistborn", "The Final Empire"), ("Mistborn", "The Well of Ascension"),
            ("Star Wars", "Heir to the Empire"), ("Star Wars", "Dark Force Rising"))]
        self.assertEqual(self.import_(*rows)["added"], 4)
        self.assertEqual(self.import_(*rows)["added"], 0)
        again = self.import_({"title": "Mistborn: The Final Empire", "authors": "A. Author"})
        self.assertEqual((again["added"], again["skipped_titles"]), (0, ["Mistborn: The Final Empire — A. Author"]))
        hit = db.match_for_scan("Mistborn", "A. Author", "9780765316882", "", "The Hero of Ages")
        self.assertEqual([b["subtitle"] for b in hit["candidates"]], [])
        hit = db.match_for_scan("Mistborn", "A. Author", "9780765316882", "", "The Well of Ascension")
        self.assertEqual([b["subtitle"] for b in hit["candidates"]], ["The Well of Ascension"])

    def test_a_missing_subtitle_does_not_make_another_book(self):
        self.import_({"title": "Educated: A Memoir", "authors": "Westover"}, {"title": "Sapiens", "authors": "Harari"})
        stats = self.import_({"title": "Educated", "subtitle": "A Memoir", "authors": "Westover"},
                             {"title": "Sapiens", "subtitle": "A Brief History of Humankind", "authors": "Harari"})
        self.assertEqual(stats["added"], 0)

    def test_import_keeps_same_titles_with_another_number(self):
        rows = [{"title": "Naruto", "series_number": str(n)} for n in (1, 2, 3)]
        self.assertEqual(self.import_(*rows)["added"], 3)
        self.assertEqual(self.import_(*rows)["skipped"], 3)

    def test_import_keeps_and_mentions_the_same_title_by_another_author(self):
        stats = self.import_({"title": "Emma", "authors": "Jane Austen"}, {"title": "Emma", "authors": "Jane Austin"},
                             {"title": "Emma", "authors": "Jane Austen"})
        self.assertEqual((stats["added"], stats["skipped"], len(stats["warnings"])), (2, 1, 1))

    def test_import_mentions_what_it_is_not_sure_about(self):
        stats = self.import_({"title": "Dune", "authors": "Frank Herbert"},
                             {"title": "Dune: Deluxe Edition", "authors": "Frank Herbert"},
                             {"title": "Dune", "authors": "Herbert"})
        self.assertEqual((stats["added"], stats["skipped"]), (2, 1))
        self.assertEqual(stats["skipped_titles"], ["Dune — Herbert"])
        self.assertEqual(len(stats["warnings"]), 1)
        self.assertIn("Dune: Deluxe Edition", stats["warnings"][0])


if __name__ == "__main__":
    unittest.main()
