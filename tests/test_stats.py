"""B35: stats and the yearly reading goal."""
from datetime import date

from app import db


def test_stats_counts_by_owner_format_decade_author_tag_and_year(client, add):
    add("Dune", authors="Frank Herbert", owner="Me", format="Paperback", published_year="1965", tags="scifi",
        page_count=500, read_at="2025-03-01")
    add("Dune Messiah", authors="Herbert, Frank", owner="Me", format="Hardcover", published_year="1969", tags="scifi",
        page_count=300, read_at="2025-06-01")
    add("Emma", authors="Jane Austen", owner="Spouse", published_year="1815")
    s = client.get("/api/stats").json()
    assert s["total"] == 3 and s["read"] == 2
    assert {o["name"]: o["count"] for o in s["owners"]} == {"Me": 2, "Spouse": 1}
    assert {d["name"]: d["count"] for d in s["decades"]} == {"1960s": 2, "1810s": 1}
    assert s["authors"][0] == {"name": "Frank Herbert", "count": 2}   # both name orders count as one author
    assert s["tags"] == [{"name": "scifi", "count": 2}]
    assert s["years"] == [{"year": "2025", "books": 2, "pages": 800}]


def test_goal_is_saved_and_shows_progress_in_config(client, add):
    year = date.today().year
    add("A", read_at=f"{year}-01-01")
    assert client.get("/api/config").json()["goal"] == 0
    assert client.put("/api/goal", json={"goal": 12}).json() == {"goal": 12}
    cfg = client.get("/api/config").json()
    assert (cfg["goal"], cfg["read_this_year"], cfg["year"]) == (12, 1, year)
    assert client.put("/api/goal", json={"goal": -1}).status_code == 422
    assert db.yearly_goal() == 12



def test_year_review(client, add):
    add("Short", authors="A One", read_at="2024-02-10", page_count=100)
    add("Long", authors="A One", read_at="2024-02-20", page_count=900)
    add("Other year", read_at="2023-05-05", page_count=50)
    add("Bought", purchased_at="2024-07-01", price="10.50")
    r = client.get("/api/year/2024").json()
    assert (r["read"], r["pages"], r["bought"], r["spent"]) == (2, 1000, 1, 10.5)
    assert r["longest"]["title"] == "Long" and r["busiest_month"] == 2
    assert r["top_authors"] == [{"name": "A One", "count": 2}] and r["per_month"][1] == 2
    assert client.get("/api/year/24").status_code == 422
    assert client.get("/api/year/1999").json()["read"] == 0
