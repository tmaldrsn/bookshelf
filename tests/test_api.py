"""API behaviour, including the barcode overwrite rules (owner rule 4)."""
from app import db

DUNE = "9780441013593"


def scan_meta(lookups, **kw):
    lookups.add(DUNE, title="Dune", authors="Frank Herbert", publisher="Ace", published_year="2005",
                page_count=612, description="Desert planet.", subtitle="Sub", **kw)


def test_create_get_update_delete(client):
    r = client.post("/api/books", json={"title": "Dune", "tags": ["SF", "sf", "classic"]})
    assert r.status_code == 201
    book = r.json()
    assert book["tags"] == ["sf", "classic"]
    assert client.put(f"/api/books/{book['id']}", json={"owner": "Sam"}).json()["owner"] == "Sam"
    assert client.get(f"/api/books/{book['id']}").json()["title"] == "Dune"
    assert client.delete(f"/api/books/{book['id']}").status_code == 200
    assert client.get(f"/api/books/{book['id']}").status_code == 404


def test_title_is_required(client):
    assert client.post("/api/books", json={"authors": "x"}).status_code == 422


def test_isbn_endpoint_rejects_bad_checksum(client):
    assert client.get("/api/isbn/9780441013594").status_code == 422


def test_isbn_endpoint_reports_ownership(client, lookups, add):
    scan_meta(lookups)
    add("Dune", isbn13=DUNE, owner="Sam")
    data = client.get(f"/api/isbn/{DUNE}").json()
    assert data["found"] and [b["owner"] for b in data["exact"]] == ["Sam"]


def test_apply_isbn_overwrites_edition_fields_and_only_fills_blanks_elsewhere(client, lookups, add):
    scan_meta(lookups)
    book = add("Dune", authors="F. Herbert", publisher="Old Press", published_year="1990", page_count=1,
               owner="Sam", tags="keep", notes="my notes", edition="Signed")
    out = client.post(f"/api/books/{book['id']}/apply-isbn", json={"isbn": DUNE}).json()
    # Edition fields: the scan wins.
    assert (out["isbn13"], out["isbn10"]) == (DUNE, "0441013597")
    assert (out["publisher"], out["published_year"], out["page_count"]) == ("Ace", "2005", 612)
    # Blank fields get filled; filled ones stay.
    assert out["description"] == "Desert planet." and out["subtitle"] == "Sub"
    assert out["authors"] == "F. Herbert"
    # Owner, tags, notes and edition details are never touched.
    assert (out["owner"], out["tags"], out["notes"], out["edition"]) == ("Sam", ["keep"], "my notes", "Signed")


def test_apply_isbn_keeps_a_cover_the_user_uploaded(client, lookups, add):
    scan_meta(lookups, cover_url="")
    lookups.by_isbn[DUNE]["cover_url"] = "https://example.com/c.jpg"
    book = add("Dune", cover_file="mine.jpg", cover_url="")
    out = client.post(f"/api/books/{book['id']}/apply-isbn", json={"isbn": DUNE}).json()
    assert out["cover_file"] == "mine.jpg" and out["cover_url"] == ""


def test_export_csv_has_rows(client, add):
    add("Dune", authors="Frank Herbert")
    text = client.get("/api/export.csv").text
    assert "Dune" in text and text.startswith("id,title")


def test_list_books_filters(add):
    add("A", owner="Sam", tags="to_read")
    add("B", owner="Alex", read_at="2026-01-01")
    assert [b["title"] for b in db.list_books(owner="Sam")] == ["A"]
    assert [b["title"] for b in db.list_books(read="read")] == ["B"]
    assert [b["title"] for b in db.list_books(read="unread")] == ["A"]


def test_search_endpoint_returns_verdict_shape(client, add):
    add("Harry Potter and the Chamber of Secrets", owner="Sam")
    add("Dune", owner="Alex")
    res = client.get("/api/search", params={"q": "Harry Potter and the Goblet of Fire"}).json()
    assert res["verdict"] == "similar" and res["owned"] == []
    res = client.get("/api/search", params={"q": "dune"}).json()
    assert res["verdict"] == "owned" and res["owned"][0]["owner"] == "Alex"


def test_books_endpoint_reports_real_total_and_pages(client, add):
    for i in range(120):
        add(f"Book {i:03d}", owner="Sam" if i % 2 else "Alex")
    r = client.get("/api/books", params={"limit": 50, "sort": "title"})
    assert len(r.json()) == 50 and r.headers["X-Total-Count"] == "120"
    r = client.get("/api/books", params={"limit": 50, "offset": 100, "sort": "title"})
    assert len(r.json()) == 20 and r.json()[0]["title"] == "Book 100"
    r = client.get("/api/books", params={"owner": "Sam", "limit": 10})
    assert len(r.json()) == 10 and r.headers["X-Total-Count"] == "60"


def test_apply_isbn_preview_lists_old_and_new_without_changing_anything(client, lookups, add):
    scan_meta(lookups)
    book = add("Dune", authors="F. Herbert", publisher="Old Press", published_year="2005", owner="Sam")
    res = client.post(f"/api/books/{book['id']}/apply-isbn/preview", json={"isbn": DUNE}).json()
    by_field = {c["field"]: c for c in res["changes"]}
    assert by_field["publisher"]["old"] == "Old Press" and by_field["publisher"]["new"] == "Ace"
    assert by_field["isbn"]["new"] == DUNE and by_field["page_count"]["new"] == 612
    assert "published_year" not in by_field          # same value: nothing to review
    assert "authors" not in by_field                 # filled already, so a scan leaves it alone
    assert db.get_book(book["id"])["publisher"] == "Old Press"


def test_apply_isbn_with_fields_keeps_what_the_user_unticked(client, lookups, add):
    scan_meta(lookups)
    book = add("Dune", publisher="Old Press", page_count=1)
    out = client.post(f"/api/books/{book['id']}/apply-isbn",
                      json={"isbn": DUNE, "fields": ["isbn", "page_count"]}).json()
    assert out["publisher"] == "Old Press"           # unticked: kept
    assert out["page_count"] == 612 and out["isbn13"] == DUNE
    out = client.post(f"/api/books/{book['id']}/apply-isbn", json={"isbn": DUNE, "fields": ["publisher"]}).json()
    assert out["publisher"] == "Ace"


def test_apply_isbn_without_the_isbn_field_leaves_isbns_alone(client, lookups, add):
    scan_meta(lookups)
    book = add("Dune", isbn13="9780345339683")
    out = client.post(f"/api/books/{book['id']}/apply-isbn", json={"isbn": DUNE, "fields": ["publisher"]}).json()
    assert out["isbn13"] == "9780345339683" and out["publisher"] == "Ace"


def test_snapshot_is_compact_and_has_no_location(client, add):
    add("Dune", authors="Frank Herbert", isbn13="9780441013593", owner="Me", location="Hall shelf", notes="secret")
    rows = client.get("/api/snapshot").json()
    assert len(rows) == 1 and rows[0]["title"] == "Dune" and rows[0]["isbn13"] == "9780441013593"
    assert set(rows[0]) == {"id", "title", "subtitle", "authors", "isbn13", "isbn10", "owner", "read_at"}


def test_library_text_format_and_cover_filters(client, add):
    add("The Hobbit", authors="J.R.R. Tolkien", format="Paperback", cover_url="https://c/x.jpg")
    add("Dune", authors="Frank Herbert", format="Hardcover")
    add("Dune Messiah", authors="Frank Herbert", format="Hardcover", series="Dune")

    def ask(**params):
        r = client.get("/api/books", params=params)
        return sorted(b["title"] for b in r.json()), r.headers["X-Total-Count"]

    assert ask(q="herbert dune") == (["Dune", "Dune Messiah"], "2")
    assert ask(q="tolk") == (["The Hobbit"], "1")
    assert ask(format="Hardcover")[1] == "2"
    assert ask(no_cover="true") == (["Dune", "Dune Messiah"], "2")
    assert ask(q="50%_") == ([], "0")   # wildcard characters are literal


def test_random_unread_respects_filters(client, add):
    add("Read one", owner="Me", page_count=200, read_at="2025-01-01")
    add("Short unread", owner="Me", page_count=150, format="Paperback", tags="scifi")
    add("Long unread", owner="Spouse", page_count=800)
    for _ in range(10):   # the read book is never picked
        assert client.get("/api/random").json()["title"] != "Read one"
    assert client.get("/api/random", params={"owner": "Spouse"}).json()["title"] == "Long unread"
    assert client.get("/api/random", params={"max_pages": 299}).json()["title"] == "Short unread"
    assert client.get("/api/random", params={"min_pages": 501}).json()["title"] == "Long unread"
    assert client.get("/api/random", params={"format": "Paperback", "tag": "scifi"}).json()["title"] == "Short unread"
    assert client.get("/api/random", params={"tag": "nothing"}).status_code == 404


def test_owns_gives_a_one_line_plain_text_answer(client, add):
    add("Dune", authors="Frank Herbert", owner="Sam", isbn13="9780441013593")
    r = client.get("/api/owns", params={"q": "dune"})
    assert r.headers["content-type"].startswith("text/plain")
    assert r.text == "Yes, you own Dune by Frank Herbert (Sam's copy)."
    assert client.get("/api/owns", params={"q": "9780441013593"}).text.startswith("Yes, you own Dune")
    assert client.get("/api/owns", params={"q": "Emma"}).text == "No, that is not in your library."
    assert client.get("/api/owns", params={"q": "Dun"}).text.startswith("Not exactly. Did you mean Dune")
    assert client.get("/api/owns").text == "Tell me a title or an ISBN."
    client.post("/api/wishes", json={"title": "Emma", "wanted_by": "Kim"})
    assert "wishlist (Kim wants it)" in client.get("/api/owns", params={"q": "emma"}).text


def test_share_target_redirects_to_a_search_for_the_title(client):
    r = client.get("/share", params={"text": "The Hobbit by J.R.R. Tolkien - Big Bookstore https://shop.example/x"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/?q=The%20Hobbit"
    assert client.get("/share", follow_redirects=False).headers["location"] == "/"


def test_every_error_has_detail_and_code(client):
    nf = client.get("/api/books/999")
    assert nf.status_code == 404 and nf.json() == {"detail": "Book not found", "code": "not_found"}
    bad = client.post("/api/books", json={"title": "X", "price": "cheap"})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid"
    assert bad.json()["detail"] == "price: price must be a number like 12.99"   # a sentence, not a list
    assert client.get("/api/nope").json()["code"] == "not_found"


def test_bulk_endpoint_is_gone_and_favicon_is_a_real_image(client):
    assert client.post("/api/books/bulk", json=[{"title": "X"}]).status_code in (404, 405, 422)
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"


def test_openapi_documents_the_book_and_error_models(client):
    spec = client.get("/openapi.json").json()
    assert "BookOut" in spec["components"]["schemas"] and "ErrorOut" in spec["components"]["schemas"]
