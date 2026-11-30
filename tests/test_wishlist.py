"""B29: the wishlist. A wish is never owned."""
from app import db


def wish(client, **kw):
    return client.post("/api/wishes", json={"title": "Dune", **kw}).json()


def test_wishes_are_not_books(client):
    wish(client, authors="Frank Herbert")
    assert client.get("/api/books").json() == []
    assert client.get("/api/config").json()["count"] == 0
    assert client.get("/api/stats").json()["total"] == 0
    assert client.get("/api/search", params={"q": "dune"}).json()["verdict"] == "none"
    assert "Dune" not in client.get("/api/export.csv").text


def test_search_shows_the_wish_and_who_wants_it(client):
    wish(client, authors="Frank Herbert", wanted_by="Sam", format="Hardcover")
    r = client.get("/api/search", params={"q": "dune"}).json()
    assert [w["wanted_by"] for w in r["wishes"]] == ["Sam"] and r["verdict"] == "none"
    assert client.get("/api/search", params={"q": "emma"}).json()["wishes"] == []


def test_scan_of_a_wished_isbn_and_upgrade_when_another_format_is_owned(client, add, lookups):
    lookups.add("9780441013593", title="Dune", authors="Frank Herbert")
    wish(client, format="Hardcover", isbn13="9780441013593")
    r = client.get("/api/isbn/9780441013593").json()
    assert len(r["wishes"]) == 1 and r["upgrade"] is False
    add("Dune", authors="Frank Herbert", isbn13="9780345339683", format="Paperback")   # another edition owned
    assert client.get("/api/isbn/9780441013593").json()["upgrade"] is True


def test_bought_it_moves_the_wish_into_the_library_keeping_details(client):
    w = wish(client, authors="Frank Herbert", wanted_by="Sam", format="Hardcover", isbn13="9780441013593")
    book = client.post(f"/api/wishes/{w['id']}/buy", json={}).json()
    assert (book["title"], book["owner"], book["format"], book["isbn13"]) == (
        "Dune", "Sam", "Hardcover", "9780441013593")
    assert client.get("/api/wishes").json() == []
    assert db.count_books() == 1
    assert client.post(f"/api/wishes/{w['id']}/buy", json={}).status_code == 404


def test_share_as_plain_text_bullets(client):
    wish(client, authors="Frank Herbert", format="Hardcover")
    client.post("/api/wishes", json={"title": "Emma"})
    text = client.get("/api/wishes/share.txt").text
    assert text == "- Dune by Frank Herbert (hardcover)\n- Emma"
    assert "http" not in text


def test_remove_a_wish_and_title_is_required(client):
    w = wish(client)
    assert client.delete(f"/api/wishes/{w['id']}").status_code == 200
    assert client.delete(f"/api/wishes/{w['id']}").status_code == 404
    assert client.post("/api/wishes", json={"title": "  "}).status_code == 422
