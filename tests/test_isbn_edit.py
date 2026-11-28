"""B05: ISBN-13 and ISBN-10 are separate fields; editing one re-derives the other."""
import pytest

from app import db

DUNE13, DUNE10 = "9780441013593", "0441013597"
HOBBIT13, HOBBIT10 = "9780261103573", "0261103571"


def test_changing_isbn13_replaces_the_old_isbn10(add):
    book = add("Dune", isbn13=DUNE13)
    assert book["isbn10"] == DUNE10
    out = db.update_book(book["id"], {"isbn13": HOBBIT13, "isbn10": DUNE10})  # the form sends both
    assert (out["isbn13"], out["isbn10"]) == (HOBBIT13, HOBBIT10)
    # ...so the book no longer matches the old edition.
    assert db.match_for_scan("", "", DUNE13, "")["exact"] == []


def test_changing_isbn10_rederives_isbn13(add):
    book = add("Dune", isbn13=DUNE13)
    out = db.update_book(book["id"], {"isbn13": DUNE13, "isbn10": HOBBIT10})
    assert (out["isbn13"], out["isbn10"]) == (HOBBIT13, HOBBIT10)


def test_clearing_isbn13_alone_clears_both(add):
    book = add("Dune", isbn13=DUNE13)
    out = db.update_book(book["id"], {"isbn13": "", "isbn10": DUNE10})
    assert (out["isbn13"], out["isbn10"]) == ("", "")


def test_clearing_isbn10_alone_clears_both(add):
    book = add("Dune", isbn13=DUNE13)
    out = db.update_book(book["id"], {"isbn13": DUNE13, "isbn10": ""})
    assert (out["isbn13"], out["isbn10"]) == ("", "")


def test_unchanged_isbns_stay_when_other_fields_change(add):
    book = add("Dune", isbn13=DUNE13)
    out = db.update_book(book["id"], {"title": "Dune!", "isbn13": DUNE13, "isbn10": DUNE10})
    assert (out["isbn13"], out["isbn10"]) == (DUNE13, DUNE10)


def test_both_changed_but_different_books_keeps_both_with_a_warning(add):
    book = add("Dune", isbn13=DUNE13)
    out = db.update_book(book["id"], {"isbn13": HOBBIT13, "isbn10": "0345339681"})
    assert (out["isbn13"], out["isbn10"]) == (HOBBIT13, "0345339681")
    assert "same book" in out["isbn_warning"]


def test_both_changed_and_matching_has_no_warning(add):
    book = add("Dune")
    out = db.update_book(book["id"], {"isbn13": DUNE13, "isbn10": DUNE10})
    assert "isbn_warning" not in out


@pytest.mark.parametrize("bad", ["123", "9780441013594", "abc", "97804410135"])
def test_bad_isbn_is_rejected_on_create_and_update(client, add, bad):
    assert client.post("/api/books", json={"title": "X", "isbn13": bad}).status_code == 422
    book = add("Y")
    r = client.put(f"/api/books/{book['id']}", json={"isbn13": bad})
    assert r.status_code == 422 and "not valid" in r.json()["detail"]
    assert db.get_book(book["id"])["isbn13"] == ""


def test_legacy_invalid_isbn_does_not_block_editing_other_fields(client, add):
    book = add("Old")
    with db.connect() as conn:
        conn.execute("UPDATE books SET isbn13 = '123' WHERE id = ?", (book["id"],))
    r = client.put(f"/api/books/{book['id']}", json={"title": "Old!", "isbn13": "123", "isbn10": ""})
    assert r.status_code == 200 and r.json()["title"] == "Old!"


def test_api_returns_warning_for_mismatched_pair(client):
    r = client.post("/api/books", json={"title": "X", "isbn13": HOBBIT13, "isbn10": DUNE10})
    assert r.status_code == 201 and r.json()["isbn_warning"]
