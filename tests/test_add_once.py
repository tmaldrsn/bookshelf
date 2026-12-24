"""On a bad connection the answer can get lost after the book was saved. Pressing the button again must not add it twice."""

import asyncio
import unittest
from unittest import mock

from app import db, lookup, main
from tests.test_search import LibraryCase


class AddOnceTests(LibraryCase):
    def add(self, *keys, title="Emma"):
        async def run():
            return await asyncio.gather(*(main.create_book(main.BookIn(title=title), idempotency_key=k) for k in keys))
        return asyncio.run(run())

    def test_same_attempt_again(self):
        first, second = self.add("k1")[0], self.add("k1")[0]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(db.count_books(), 1)

    def test_again_while_the_first_is_still_running(self):
        async def slow_cover(url):
            await asyncio.sleep(0.01)
            return ""

        async def run():
            book = main.BookIn(title="Emma", cover_url="http://covers/x.jpg")
            return await asyncio.gather(*(main.create_book(book, idempotency_key="k2") for _ in range(3)))

        with mock.patch.object(lookup, "download_cover", slow_cover):
            self.assertEqual(len({b["id"] for b in asyncio.run(run())}), 1)
        self.assertEqual(db.count_books(), 1)

    def test_a_second_copy_on_purpose(self):
        self.add("k3", "k4", "", "")
        self.assertEqual(db.count_books(), 4)


if __name__ == "__main__":
    unittest.main()
