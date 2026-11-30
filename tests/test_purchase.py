"""B43: purchase and condition fields."""
import asyncio

import pytest

from app import db, importer


def test_fields_round_trip_through_the_api(client):
    r = client.post("/api/books", json={
        "title": "Dune", "price": "$12,50", "purchased_at": "2026-01-02", "purchased_from": "Book Barn",
        "condition": "Very good", "signed": True, "first_printing": True})
    assert r.status_code == 201
    b = r.json()
    assert (b["price"], b["purchased_at"], b["purchased_from"], b["condition"]) == (
        "12.50", "2026-01-02", "Book Barn", "Very good")
    assert b["signed"] == 1 and b["first_printing"] == 1
    back = client.put(f"/api/books/{b['id']}", json={"signed": False}).json()
    assert back["signed"] == 0 and back["first_printing"] == 1


@pytest.mark.parametrize("bad", [{"price": "cheap"}, {"price": "-3"}, {"purchased_at": "yesterday"},
                                 {"condition": "Mint-ish"}])
def test_invalid_values_are_rejected(client, bad):
    assert client.post("/api/books", json={"title": "X", **bad}).status_code == 422


def test_filters_by_signed_first_printing_and_condition(client, add):
    add("A", signed=1, condition="Good")
    add("B", first_printing=1)
    add("C")
    ask = lambda **p: sorted(b["title"] for b in client.get("/api/books", params=p).json())  # noqa: E731
    assert ask(signed="true") == ["A"] and ask(first_printing="true") == ["B"] and ask(condition="Good") == ["A"]


def test_csv_export_and_import_include_the_new_columns(client, add):
    add("Dune", price="9.99", purchased_from="Shop", signed=1)
    header, row = client.get("/api/export.csv").text.splitlines()[:2]
    cols = header.split(",")
    assert {"price", "purchased_at", "purchased_from", "condition", "signed", "first_printing"} <= set(cols)
    assert "9.99" in row
    stats = asyncio.run(importer.import_rows(
        [importer.normalize_row({"title": "Emma", "price": "n/a", "bought from": "Web", "signed": "yes"})],
        enrich=False, dry_run=False))
    assert stats["added"] == 1
    emma = db.list_books(q="emma")[0]
    assert emma["price"] == "" and emma["purchased_from"] == "Web" and emma["signed"] == 1


def test_an_old_database_gains_the_columns_without_losing_data(add):
    add("Keep me")
    with db.connect() as conn:
        conn.execute("ALTER TABLE books DROP COLUMN price")   # as if created by an older version
    db.init()
    assert db.list_books()[0]["title"] == "Keep me" and db.list_books()[0]["price"] == ""
