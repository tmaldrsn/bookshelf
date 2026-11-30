"""B06: edition fields only come from the exact edition, never from a work-level search hit."""
import asyncio

import pytest

from app import lookup

DUNE = "9780441013593"
WORK_HIT = {"title": "Dune", "subtitle": "", "authors": "Frank Herbert", "isbn13": DUNE, "isbn10": "",
            "publisher": "First Work Publisher", "published_year": "1965", "page_count": 500,
            "description": "", "categories": ["fiction"], "cover_url": "https://c/work.jpg",
            "source": "Open Library"}


@pytest.fixture
def remote(monkeypatch):
    """Stub the three outbound calls behind lookup_isbn."""
    state = {"google": [], "ol_search": [WORK_HIT], "ol_edition": None}

    def fake_client():
        return object()

    async def google(_c, _q, _n=5):
        state["calls"] += 1
        return [dict(x) for x in state["google"]]

    async def ol_search(_c, **_k):
        return [dict(x) for x in state["ol_search"]]

    async def ol_edition(_c, _isbn):
        return dict(state["ol_edition"]) if state["ol_edition"] else None

    monkeypatch.setattr(lookup, "_client", fake_client)
    monkeypatch.setattr(lookup, "google_search", google)
    monkeypatch.setattr(lookup, "openlibrary_search", ol_search)
    monkeypatch.setattr(lookup, "openlibrary_edition", ol_edition)
    state["calls"] = 0
    yield state


def test_work_level_search_does_not_supply_publisher_year_or_pages(remote):
    meta = asyncio.run(lookup.lookup_isbn(DUNE))
    assert meta["title"] == "Dune" and meta["authors"] == "Frank Herbert"
    assert meta["cover_url"] == "https://c/work.jpg"
    assert (meta["publisher"], meta["published_year"], meta["page_count"]) == ("", "", None)


def test_exact_edition_record_supplies_edition_fields(remote):
    remote["ol_edition"] = {"title": "Dune", "subtitle": "", "publisher": "Ace", "published_year": "2005",
                            "page_count": 612, "cover_url": "", "source": "Open Library"}
    meta = asyncio.run(lookup.lookup_isbn(DUNE))
    assert (meta["publisher"], meta["published_year"], meta["page_count"]) == ("Ace", "2005", 612)


def test_google_books_wins_and_work_hit_only_fills_non_edition_gaps(remote):
    remote["google"] = [{"title": "Dune", "subtitle": "", "authors": "", "isbn13": DUNE, "isbn10": "",
                         "publisher": "Ace", "published_year": "", "page_count": None, "description": "d",
                         "categories": [], "cover_url": "", "source": "Google Books"}]
    meta = asyncio.run(lookup.lookup_isbn(DUNE))
    assert meta["publisher"] == "Ace" and meta["authors"] == "Frank Herbert"
    assert meta["published_year"] == "" and meta["page_count"] is None


def test_unknown_isbn_returns_none(remote):
    remote["ol_search"] = []
    assert asyncio.run(lookup.lookup_isbn(DUNE)) is None


def test_repeat_lookups_are_served_from_the_sqlite_cache(remote):
    asyncio.run(lookup.lookup_isbn(DUNE))
    remote["ol_search"] = []
    assert asyncio.run(lookup.lookup_isbn(DUNE))["title"] == "Dune"
    assert remote["calls"] == 1


def test_expired_cache_entries_are_fetched_again(remote, monkeypatch):
    asyncio.run(lookup.lookup_isbn(DUNE))
    monkeypatch.setattr(lookup, "CACHE_SECONDS", -1)
    asyncio.run(lookup.lookup_isbn(DUNE))
    assert remote["calls"] == 2


def test_google_429_pauses_google_for_a_while(monkeypatch):
    import httpx

    monkeypatch.setattr(lookup, "_google_blocked_until", 0.0)
    hits = []

    class Client:
        async def get(self, url, params=None):
            hits.append(url)
            return httpx.Response(429, request=httpx.Request("GET", url))

    assert asyncio.run(lookup.google_search(Client(), "isbn:1")) == []
    assert asyncio.run(lookup.google_search(Client(), "isbn:2")) == []
    assert len(hits) == 1   # the second call never left the machine
    monkeypatch.setattr(lookup, "_google_blocked_until", 0.0)


def test_scanning_an_owned_isbn_answers_without_any_online_lookup(client, lookups, add):
    add("Dune", authors="Frank Herbert", isbn13=DUNE)
    r = client.get(f"/api/isbn/{DUNE}").json()
    assert [b["title"] for b in r["exact"]] == ["Dune"]
    assert lookups.calls == []
