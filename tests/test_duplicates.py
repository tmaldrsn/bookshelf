"""find_existing, match_for_scan and the importer's edition-aware duplicate rule."""
import asyncio

from app import db, importer


def test_find_existing_by_isbn(add):
    add("Dune", isbn13="9780441013593")
    assert [b["title"] for b in db.find_existing("anything", isbn10="0441013597")] == ["Dune"]


def test_find_existing_main_title_ignores_subtitle(add):
    add("Dune", authors="Frank Herbert")
    assert len(db.find_existing("Dune: Deluxe Edition", "Frank Herbert")) == 1


def test_find_existing_requires_author_surname_when_known(add):
    add("Dune", authors="Frank Herbert")
    assert db.find_existing("Dune", "Someone Else") == []


def test_find_existing_does_not_match_a_different_title(add):
    add("Dune Messiah", authors="Frank Herbert")
    assert db.find_existing("Dune", "Frank Herbert") == []


def test_match_for_scan_sorts_exact_candidates_and_other_editions(add):
    exact = add("Dune", authors="Frank Herbert", isbn13="9780441013593")
    unscanned = add("Dune", authors="Frank Herbert")
    other = add("Dune", authors="Frank Herbert", isbn13="9780345339683")
    res = db.match_for_scan("Dune", "Frank Herbert", "9780441013593", "")
    assert [b["id"] for b in res["exact"]] == [exact["id"]]
    assert [b["id"] for b in res["candidates"]] == [unscanned["id"]]
    assert [b["id"] for b in res["other_editions"]] == [other["id"]]


def test_importer_skips_same_isbn_but_not_a_different_edition(add):
    add("Dune", authors="Frank Herbert", isbn13="9780441013593")
    rows = [
        {"title": "Dune", "authors": "Frank Herbert", "isbn13": "9780441013593"},
        {"title": "Dune", "authors": "Frank Herbert", "isbn13": "9780345339683"},
    ]
    stats = asyncio.run(importer.import_rows(rows, enrich=False, dry_run=False))
    assert stats["added"] == 1 and stats["skipped"] == 1
    assert db.count_books() == 2


def test_importer_skips_same_title_and_author_without_isbn(add):
    add("The Hobbit", authors="J.R.R. Tolkien")
    stats = asyncio.run(importer.import_rows(
        [{"title": "The Hobbit", "authors": "J.R.R. Tolkien"}], enrich=False, dry_run=False))
    assert stats == {"added": 0, "skipped": 1, "enriched": 0, "unmatched": 0}


def test_importer_dry_run_changes_nothing():
    stats = asyncio.run(importer.import_rows([{"title": "New Book"}], enrich=False, dry_run=True))
    assert stats["added"] == 1 and db.count_books() == 0
