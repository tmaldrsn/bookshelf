"""B48: new releases by authors you own."""
import asyncio
from datetime import date

import pytest

from app import db, lookup, releases

YEAR = date.today().year


@pytest.fixture
def ol(monkeypatch):
    state = {"docs": {}, "calls": []}

    async def works_by(_client, author, limit=12):
        state["calls"].append(author)
        return [dict(d) for d in state["docs"].get(author, [])]

    monkeypatch.setattr(lookup, "_client", lambda: object())
    monkeypatch.setattr(lookup, "openlibrary_works_by", works_by)
    monkeypatch.setattr(releases, "PAUSE", 0)
    return state


def own_three(add, author="Brandon Sanderson"):
    for t in ("Mistborn", "Elantris", "Warbreaker"):
        add(t, authors=author)


def doc(title, year=YEAR, author="Brandon Sanderson", key=None):
    return {"key": key or f"/works/{title}", "title": title, "first_publish_year": year, "author_name": [author]}


def test_only_authors_with_several_books_are_followed(add):
    own_three(add)
    add("One-off", authors="Someone Else")
    assert releases.followed_authors() == [("Brandon Sanderson", 3)]


def test_new_titles_become_suggestions_and_owned_or_old_ones_do_not(add, ol):
    own_three(add)
    ol["docs"]["Brandon Sanderson"] = [doc("Wind and Truth"), doc("Mistborn"), doc("Old Book", YEAR - 10),
                                       doc("Not Him", author="Other Writer")]
    assert asyncio.run(releases.check()) == 1
    assert [r["title"] for r in db.list_releases()] == ["Wind and Truth"]
    assert asyncio.run(releases.check()) == 0   # never suggested twice


def test_wished_for_titles_are_not_suggested(add, ol):
    own_three(add)
    db.add_wish({"title": "Wind and Truth", "authors": "Brandon Sanderson"})
    ol["docs"]["Brandon Sanderson"] = [doc("Wind and Truth")]
    assert asyncio.run(releases.check()) == 0


def test_wish_and_dismiss_endpoints(client, add, ol):
    own_three(add)
    ol["docs"]["Brandon Sanderson"] = [doc("Wind and Truth"), doc("Tress of the Emerald Sea", key="/works/tress")]
    assert client.post("/api/releases/check").json() == {"found": 2}
    assert client.get("/api/config").json()["releases"] == 2
    first, second = client.get("/api/releases").json()
    assert client.post(f"/api/releases/{first['id']}/dismiss").status_code == 200
    wish = client.post(f"/api/releases/{second['id']}/wish").json()
    assert wish["title"] == second["title"] and wish["authors"] == "Brandon Sanderson"
    assert client.get("/api/releases").json() == []
    assert client.post("/api/releases/999/dismiss").status_code == 404
    assert db.count_books() == 3   # suggestions and wishes are never books
    assert asyncio.run(releases.check()) == 0   # dismissed and wished ones stay gone


def test_check_is_due_weekly(ol):
    assert releases.due()
    asyncio.run(releases.check())
    assert not releases.due()


def test_a_failing_author_does_not_stop_the_others(add, ol, monkeypatch):
    own_three(add)
    own_three(add, "Other Writer")

    async def flaky(_client, author, limit=12):
        if author == "Brandon Sanderson":
            raise RuntimeError("boom")
        return [doc("Fresh", author="Other Writer")]

    monkeypatch.setattr(lookup, "openlibrary_works_by", flaky)
    assert asyncio.run(releases.check()) == 1
