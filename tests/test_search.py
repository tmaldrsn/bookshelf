"""Search verdicts (B01): ISBN first, then strict main-title match, everything else is a suggestion."""
import pytest

from app import db


@pytest.fixture
def shelf(add):
    add("Harry Potter and the Chamber of Secrets", authors="J.K. Rowling", isbn13="9780439064873", owner="Sam")
    add("The Name of the Wind", authors="Patrick Rothfuss", owner="Alex")
    add("Dune", authors="Frank Herbert", isbn13="9780441013593", owner="Sam")
    add("Dune Messiah", authors="Frank Herbert", owner="Sam")
    add("The Hobbit", authors="J.R.R. Tolkien", owner="Alex")
    add("Cooking for Two", authors="Someone Else", notes="Recipe inspired by Dune and spice", owner="Sam")


def titles(rows):
    return [r["title"] for r in rows]


def test_goblet_of_fire_is_not_owned_when_only_chamber_of_secrets_is(shelf):
    res = db.search("Harry Potter and the Goblet of Fire")
    assert res["owned"] == []
    assert "Harry Potter and the Chamber of Secrets" in titles(res["similar"])


def test_name_of_the_rose_is_not_the_name_of_the_wind(shelf):
    res = db.search("The Name of the Rose")
    assert res["owned"] == []
    assert "The Name of the Wind" in titles(res["similar"])


def test_dune_owned_once_with_messiah_and_notes_demoted(shelf):
    res = db.search("Dune")
    assert titles(res["owned"]) == ["Dune"]
    assert "Dune Messiah" in titles(res["similar"])
    assert titles(res["mentioned"]) == ["Cooking for Two"]


def test_isbn_match_is_owned_with_hyphens_and_as_isbn10(shelf):
    assert titles(db.search("978-0-441-01359-3")["owned"]) == ["Dune"]
    assert titles(db.search("0441013597")["owned"]) == ["Dune"]


def test_exact_main_title_ignoring_case_article_and_subtitle_is_owned(shelf):
    assert titles(db.search("the hobbit")["owned"]) == ["The Hobbit"]
    assert titles(db.search("Hobbit")["owned"]) == ["The Hobbit"]
    assert titles(db.search("The Hobbit: or There and Back Again")["owned"]) == ["The Hobbit"]


def test_small_typo_in_a_long_word_is_owned_but_a_different_word_is_not(shelf):
    assert titles(db.search("Harry Potter and the Chamber of Secrts")["owned"]) == [
        "Harry Potter and the Chamber of Secrets"]
    assert db.search("The Name of the Rose")["owned"] == []


def test_author_only_query_is_related_not_owned(shelf):
    res = db.search("Tolkien")
    assert res["owned"] == []
    assert titles(res["similar"]) == ["The Hobbit"]


def test_title_plus_author_is_owned(shelf):
    assert titles(db.search("Dune Frank Herbert")["owned"]) == ["Dune"]


def test_total_is_real_when_results_are_capped(add):
    for i in range(40):
        add(f"Dune Chronicle {i}", authors="X")
    res = db.search("Dune", limit=25)
    assert res["total"] == 40
    assert len(res["similar"]) <= 25


def test_nothing_found(shelf):
    res = db.search("Zzyzx Qwerty")
    assert res["verdict"] == "none" and res["owned"] == [] and res["similar"] == []


def test_summary_is_cached_until_the_library_changes(add, client):
    add("Dune", tags="scifi", owner="Me")
    assert client.get("/api/config").json()["count"] == 1
    assert client.get("/api/config").json()["tags"] == ["scifi"]
    add("Emma", tags="classic", owner="Spouse")        # a write from "another process" must show up
    cfg = client.get("/api/config").json()
    assert cfg["count"] == 2 and set(cfg["tags"]) == {"scifi", "classic"}


def test_typo_suggestions_see_new_and_renamed_books_immediately(add):
    book = add("Harry Potter and the Goblet of Fire", authors="J.K. Rowling")
    assert db.search("harry poter")["similar"][0]["id"] == book["id"]
    db.update_book(book["id"], {"title": "Middlemarch", "authors": "George Eliot"})
    assert db.search("harry poter")["similar"] == []
    assert db.search("middlemarh")["owned"][0]["title"] == "Middlemarch"


def test_typo_search_stays_fast_on_a_big_library(add):
    import time

    for i in range(1500):
        add(f"Novel number {i} about people", authors=f"Author{i} Surname{i}")
    db.search("zzz")   # warm the in-memory catalog
    t = time.perf_counter()
    db.search("harry poter and the gobet of fire")
    assert time.perf_counter() - t < 0.5
