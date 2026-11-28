"""Search verdicts. The B01 audit queries are expected to fail until B01 lands."""
import pytest

from app import db

B01 = pytest.mark.xfail(strict=True, reason="B01 not built yet")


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


@B01
def test_goblet_of_fire_is_not_owned_when_only_chamber_of_secrets_is(shelf):
    res = db.search("Harry Potter and the Goblet of Fire")
    assert res["owned"] == []
    assert "Harry Potter and the Chamber of Secrets" in titles(res["similar"])


@B01
def test_name_of_the_rose_is_not_the_name_of_the_wind(shelf):
    res = db.search("The Name of the Rose")
    assert res["owned"] == []
    assert "The Name of the Wind" in titles(res["similar"])


@B01
def test_dune_owned_once_with_messiah_and_notes_demoted(shelf):
    res = db.search("Dune")
    assert titles(res["owned"]) == ["Dune"]
    assert "Dune Messiah" in titles(res["similar"])
    assert titles(res["mentioned"]) == ["Cooking for Two"]


@B01
def test_isbn_match_is_owned_with_hyphens_and_as_isbn10(shelf):
    assert titles(db.search("978-0-441-01359-3")["owned"]) == ["Dune"]
    assert titles(db.search("0441013597")["owned"]) == ["Dune"]


@B01
def test_exact_main_title_ignoring_case_article_and_subtitle_is_owned(shelf):
    assert titles(db.search("the hobbit")["owned"]) == ["The Hobbit"]
    assert titles(db.search("Hobbit")["owned"]) == ["The Hobbit"]
    assert titles(db.search("The Hobbit: or There and Back Again")["owned"]) == ["The Hobbit"]


@B01
def test_small_typo_in_a_long_word_is_owned_but_a_different_word_is_not(shelf):
    assert titles(db.search("Harry Potter and the Chamber of Secrts")["owned"]) == [
        "Harry Potter and the Chamber of Secrets"]
    assert db.search("The Name of the Rose")["owned"] == []


@B01
def test_author_only_query_is_related_not_owned(shelf):
    res = db.search("Tolkien")
    assert res["owned"] == []
    assert titles(res["similar"]) == ["The Hobbit"]


@B01
def test_title_plus_author_is_owned(shelf):
    assert titles(db.search("Dune Frank Herbert")["owned"]) == ["Dune"]


@B01
def test_total_is_real_when_results_are_capped(add):
    for i in range(40):
        add(f"Dune Chronicle {i}", authors="X")
    res = db.search("Dune", limit=25)
    assert res["total"] == 40
    assert len(res["similar"]) <= 25


@B01
def test_nothing_found(shelf):
    res = db.search("Zzyzx Qwerty")
    assert res["verdict"] == "none" and res["owned"] == [] and res["similar"] == []
