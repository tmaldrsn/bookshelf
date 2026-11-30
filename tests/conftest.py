"""Shared fixtures: a throwaway data directory per test and no network access."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

# app.main opens the database at import time, so point it somewhere disposable first.
_BOOT_DIR = tempfile.mkdtemp(prefix="bookshelf-test-boot-")
os.environ["BOOKSHELF_DATA_DIR"] = _BOOT_DIR
os.environ["BOOKSHELF_RELEASE_CHECK"] = "0"   # never look for new releases from a test

import pytest  # noqa: E402

from app import db, lookup  # noqa: E402


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own empty database and covers folder."""
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "COVERS_DIR", tmp_path / "covers")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "bookshelf.db")
    db.init()
    return tmp_path


@pytest.fixture(autouse=True)
def free_app_port(monkeypatch: pytest.MonkeyPatch) -> int:
    """Point the app's port at one nothing listens on, so a real running app can't affect restore checks."""
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("BOOKSHELF_PORT", str(port))
    monkeypatch.setenv("BOOKSHELF_HOST", "127.0.0.1")
    return port


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    """Anything that tries to open a real HTTP client fails loudly."""
    def boom(*_a, **_k):
        raise AssertionError("test tried to use the network")

    monkeypatch.setattr(lookup, "_client", boom)


class Lookups:
    """Canned metadata keyed by ISBN-13 (what Google Books / Open Library would return)."""

    def __init__(self) -> None:
        self.by_isbn: dict[str, dict] = {}
        self.queries: list[dict] = []
        self.calls: list[str] = []

    def add(self, isbn13: str, **meta) -> None:
        i13, i10 = db.normalize_isbns(isbn13, None)
        self.by_isbn[i13] = {
            "title": "", "subtitle": "", "authors": "", "publisher": "", "published_year": "",
            "page_count": None, "description": "", "categories": [], "cover_url": "",
            "source": "stub", **meta, "isbn13": i13, "isbn10": i10,
        }


@pytest.fixture
def lookups(monkeypatch: pytest.MonkeyPatch) -> Lookups:
    stub = Lookups()

    async def lookup_isbn(isbn: str):
        stub.calls.append(isbn)
        i13, _ = db.normalize_isbns(db.clean_isbn(isbn), None)
        meta = stub.by_isbn.get(i13)
        return dict(meta) if meta else None

    async def lookup_query(q: str, limit: int = 8):
        return list(stub.queries)

    async def lookup_title(title: str, author: str = "", limit: int = 5):
        return list(stub.queries)

    async def enrich(title: str, authors: list[str], isbn: str = ""):
        return stub.queries[0] if stub.queries else None

    async def download_cover(url: str) -> str:
        return ""

    monkeypatch.setattr(lookup, "lookup_isbn", lookup_isbn)
    monkeypatch.setattr(lookup, "lookup_query", lookup_query)
    monkeypatch.setattr(lookup, "lookup_title", lookup_title)
    monkeypatch.setattr(lookup, "enrich", enrich)
    monkeypatch.setattr(lookup, "download_cover", download_cover)
    return stub


@pytest.fixture
def client(lookups):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


@pytest.fixture
def add():
    def _add(title: str, **kw) -> dict:
        return db.create_book({"title": title, **kw})

    return _add
