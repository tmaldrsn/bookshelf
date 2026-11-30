"""B18: author sort by surname, titles without The/A/An, series order."""
import pytest

from app import db


def titles(sort):
    return [b["title"] for b in db.list_books(sort=sort)]


def test_author_sort_uses_the_surname(add):
    add("Z book", authors="Aaron Zeller")
    add("A book", authors="Zack Adams")
    assert titles("author") == ["A book", "Z book"]


@pytest.mark.parametrize("authors", ["J.R.R. Tolkien", "Tolkien, J.R.R."])
def test_both_name_orders_give_the_same_key(authors):
    assert db.author_sort_key(authors) == db.author_sort_key("J.R.R. Tolkien")


def test_first_author_decides_and_suffixes_are_ignored(add):
    assert db.author_sort_key("Martin Luther King Jr., Coretta Scott King") == db.author_sort_key("Martin Luther King")
    assert db.author_sort_key("Terry Pratchett & Neil Gaiman").startswith("pratchett")


def test_title_sort_skips_leading_articles(add):
    add("The Hobbit")
    add("Emma")
    add("A Game of Thrones")
    add("An Ice Cream")
    assert titles("title") == ["Emma", "A Game of Thrones", "The Hobbit", "An Ice Cream"]


def test_series_sort_orders_by_series_then_number_and_puts_loners_last(add):
    add("Two", series="Dune", series_number="2")
    add("Ten", series="Dune", series_number="10")
    add("One", series="Dune", series_number="1")
    add("Alone")
    add("Other", series="Axis", series_number="1")
    assert titles("series") == ["Other", "One", "Two", "Ten", "Alone"]


def test_editing_a_book_updates_its_sort_keys(add):
    b = add("Zebra", authors="Zed Zed")
    add("Apple", authors="Amy Ames")
    db.update_book(b["id"], {"authors": "Aaron Aaa"})
    assert titles("author") == ["Zebra", "Apple"]


def test_existing_books_get_sort_keys_when_the_columns_are_added(add):
    b = add("The Hobbit", authors="J.R.R. Tolkien")
    with db.connect() as conn:
        conn.execute("UPDATE books SET sort_title = '', sort_author = '', sort_series = '' WHERE id = ?", (b["id"],))
    db.init()
    with db.connect() as conn:
        assert conn.execute("SELECT sort_title FROM books").fetchone()[0] == "hobbit"
