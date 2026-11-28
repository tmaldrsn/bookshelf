"""B09: small validation gaps."""
import csv
import io
from datetime import date, timedelta

from app import db


def test_copies_must_be_at_least_one(client):
    assert client.post("/api/books", json={"title": "X", "copies": 0}).status_code == 422
    assert client.post("/api/books", json={"title": "X", "copies": -3}).status_code == 422
    assert client.post("/api/books", json={"title": "X", "copies": 2}).status_code == 201


def test_finished_date_cannot_be_in_the_future(client):
    assert client.post("/api/books", json={"title": "X", "read_at": "2999-01-01"}).status_code == 422
    today = date.today().isoformat()
    assert client.post("/api/books", json={"title": "X", "read_at": today}).status_code == 201
    tomorrow = (date.today() + timedelta(days=1)).isoformat()  # timezone slack
    assert client.post("/api/books", json={"title": "X", "read_at": tomorrow}).status_code == 201
    assert client.post("/api/books", json={"title": "X", "read_at": "2000-01-01"}).status_code == 201


def test_tag_filter_treats_underscore_and_percent_literally(add):
    add("A", tags="to_read")
    add("B", tags="toxread")
    add("C", tags="100%")
    add("D", tags="1000")
    assert [b["title"] for b in db.list_books(tag="to_read")] == ["A"]
    assert [b["title"] for b in db.list_books(tag="100%")] == ["C"]
    assert db.count_books(tag="to_read") == 1


def test_csv_export_escapes_formula_cells(client, add):
    add("=HYPERLINK(\"http://x\")", authors="+1+1", notes="@SUM(A1)", description="-2+3", publisher="fine")
    rows = list(csv.DictReader(io.StringIO(client.get("/api/export.csv").text)))
    r = rows[0]
    assert r["title"].startswith("'=") and r["authors"] == "'+1+1"
    assert r["notes"] == "'@SUM(A1)" and r["description"] == "'-2+3" and r["publisher"] == "fine"


def test_rebuild_search_index(add):
    add("Dune", authors="Frank Herbert", tags="opera")
    with db.connect() as conn:
        conn.execute("DELETE FROM books_fts")
    assert db.search("opera")["verdict"] == "none"          # the index is empty, so the tag is not found
    assert db.rebuild_fts() == 1
    assert [b["title"] for b in db.search("opera")["similar"]] == ["Dune"]
