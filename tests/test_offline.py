"""No answer from Google Books and Open Library isn't the same as "there is no such book"."""

import asyncio
import contextlib
import io
import unittest
from unittest import mock

import httpx

from app import db, importer, lookup, main
from tests.test_search import LibraryCase


def online(handler):
    return mock.patch.object(lookup, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def unreachable(request):
    raise httpx.ConnectError("no network", request=request)


def nothing_found(request):
    if "/isbn/" in request.url.path:
        return httpx.Response(404)
    return httpx.Response(200, json={"items": [], "docs": []})


class ScanTests(LibraryCase):
    def setUp(self):
        super().setUp()
        db.create_book({"title": "Persuasion", "authors": "Jane Austen"})

    def scan(self, handler):
        with online(handler):
            return asyncio.run(main.by_isbn("9780141439686"))

    def test_scan_tells_that_it_could_not_compare(self):
        hit = self.scan(unreachable)
        self.assertEqual((hit["found"], hit["online"], hit["unscanned"]), (False, False, 1))
        hit = self.scan(nothing_found)
        self.assertEqual((hit["found"], hit["online"], hit["unscanned"]), (False, True, 1))

    def test_one_service_answering_is_enough(self):
        def google_down(request):
            if "googleapis" in request.url.host:
                return httpx.Response(429)
            return nothing_found(request)
        self.assertTrue(self.scan(google_down)["online"])

    def test_the_isbn_can_still_be_attached(self):
        with online(unreachable):
            book = asyncio.run(main.apply_isbn(1, main.ApplyIsbn(isbn="9780141439686")))
        self.assertEqual((book["isbn13"], book["details_found"]), ("9780141439686", False))


class LookupTests(unittest.TestCase):
    def test_autofill_says_so(self):
        with online(unreachable), self.assertRaises(main.HTTPException) as e:
            asyncio.run(main.lookup_books("dune messiah"))
        self.assertIn("can't be reached", e.exception.detail)
        with online(nothing_found):
            self.assertEqual(asyncio.run(main.lookup_books("dune messiah")), [])


class EnrichTests(LibraryCase):
    def enrich(self, handler):
        rows = [{"title": "Middlemarch", "authors": "George Eliot"}, {"title": "Emma", "isbn13": "9780141439587"}]
        with online(handler), mock.patch.object(importer, "RETRY_SECONDS", 0), \
                contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(importer.import_rows(rows, enrich=True, dry_run=False))

    def test_import_stops_instead_of_adding_bare_books(self):
        with self.assertRaises(lookup.Unavailable):
            self.enrich(unreachable)
        self.assertEqual(db.count_books(), 0)

    def test_books_nobody_knows_are_still_added(self):
        self.assertEqual(self.enrich(nothing_found)["added"], 2)


if __name__ == "__main__":
    unittest.main()
