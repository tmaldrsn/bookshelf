"""B32: series pages, missing numbers, and the series note on a scan."""
from app import db


def test_series_summary_orders_books_and_lists_missing_numbers(client, add):
    add("Book 3", series="Dune", series_number="3")
    add("Book 1", series="Dune", series_number="1")
    add("Book 2", series="dune", series_number="2")      # same series, different case
    add("Book 5", series="Dune", series_number="5")
    s = client.get("/api/series", params={"name": "Dune"}).json()
    assert [b["title"] for b in s["books"]] == ["Book 1", "Book 2", "Book 3", "Book 5"]
    assert s["owned_text"] == "#1–#3, #5" and s["total"] == 0 and s["missing"] == []
    saved = client.put("/api/series", json={"name": "Dune", "total": 7}).json()
    assert saved["missing"] == [4, 6, 7] and saved["owned_count"] == 4
    assert client.put("/api/series", json={"name": "Dune", "total": 0}).json()["total"] == 0
    assert client.get("/api/series", params={"name": "Nothing"}).status_code == 404


def test_ranges_helper():
    assert db._ranges([1, 2, 3, 5, 7, 8]) == "#1–#3, #5, #7–#8"
    assert db._ranges([]) == ""


def test_scan_of_a_book_in_a_series_says_what_you_own(client, add, lookups):
    add("One", series="Saga", series_number="1", isbn13="9780441013593")
    add("Two", series="Saga", series_number="2", isbn13="9780345339683")
    lookups.add("9780441013593", title="One", authors="")
    r = client.get("/api/isbn/9780441013593").json()
    assert r["series"] == {"name": "Saga", "owned_text": "#1–#2", "total": 0, "this": "1"}
    assert client.get("/api/isbn/9780306406157").json()["series"] is None


def test_author_names_on_the_book_page_link_to_the_library_filter(client, add):
    add("Good Omens", authors="Terry Pratchett, Neil Gaiman")
    names = sorted(b["title"] for b in client.get("/api/books", params={"q": "Gaiman"}).json())
    assert names == ["Good Omens"]
