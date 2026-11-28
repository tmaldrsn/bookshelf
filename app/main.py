"""Bookshelf: a small home-library app. Run with `uv run bookshelf`."""

from __future__ import annotations

import asyncio
import csv
import io
import os
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, File, HTTPException, Response, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field, field_validator  # noqa: E402

from . import db, lookup  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
OWNERS = [o.strip() for o in os.environ.get("BOOKSHELF_OWNERS", "Me,Spouse,Shared").split(",") if o.strip()]
FORMATS = ["Hardcover", "Paperback", "Mass market", "Box set", "Ebook", "Audiobook"]
MAX_UPLOAD = 25 * 1024 * 1024

db.init()
app = FastAPI(title="Bookshelf")


class BookIn(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    authors: str | None = None
    isbn13: str | None = None
    isbn10: str | None = None
    publisher: str | None = None
    published_year: str | None = None
    series: str | None = None
    series_number: str | None = None
    edition: str | None = None
    format: str | None = None
    page_count: int | None = None
    description: str | None = None
    owner: str | None = None
    location: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    cover_url: str | None = None
    copies: int | None = Field(None, ge=1, le=1000)
    read_at: str | None = None   # YYYY-MM-DD, or "" for unread

    @field_validator("read_at")
    @classmethod
    def _check_read_at(cls, v: str | None) -> str | None:
        v = (v or "").strip() if v is not None else None
        if v:
            try:
                day = date.fromisoformat(v)
            except ValueError as e:
                raise ValueError("read_at must be a date like 2026-11-15") from e
            # One day of slack: the phone may be a timezone ahead of this machine.
            if day > date.today() + timedelta(days=1):
                raise ValueError("read_at can't be in the future")
        return v


async def _with_cover(data: dict, existing: dict | None = None) -> dict:
    """Download a remote cover_url into the local cache when it changed."""
    url = data.get("cover_url")
    if url and url.startswith("http") and (not existing or existing.get("cover_url") != url
                                           or not existing.get("cover_file")):
        name = await lookup.download_cover(url)
        if name:
            data["cover_file"] = name
            if existing and existing.get("cover_file"):
                lookup.delete_cover(existing["cover_file"])
    return data


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Image too large (25 MB max)")
    if not data:
        raise HTTPException(400, "Empty upload")
    return data


# ---------- books ----------

@app.get("/api/config")
def config():
    facets = db.facets()
    facets["owners"] = list(dict.fromkeys([*OWNERS, *facets["owners"]]))
    return {"formats": FORMATS, "count": db.count_books(), "missing_isbn": db.count_missing_isbn(), **facets}


@app.get("/api/search")
def search(q: str = "", limit: int = 25):
    return db.search(q, min(limit, 100))


@app.get("/api/books")
def list_books(response: Response, owner: str = "", tag: str = "", location: str = "", sort: str = "recent",
               limit: int = 500, offset: int = 0, missing_isbn: bool = False, read: str = ""):
    """One page of books. The real number of matches (not just this page) is in X-Total-Count."""
    response.headers["X-Total-Count"] = str(db.count_books(owner, tag, location, missing_isbn, read))
    return db.list_books(owner, tag, location, sort, max(1, min(limit, 2000)), max(0, offset), missing_isbn, read)


@app.post("/api/books", status_code=201)
async def create_book(book: BookIn):
    data = book.model_dump(exclude_none=True)
    if not data.get("title"):
        raise HTTPException(422, "Title is required")
    try:
        return db.create_book(await _with_cover(data))
    except db.IsbnError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/books/bulk", status_code=201)
async def create_books(books: list[BookIn]):
    items = [b.model_dump(exclude_none=True) for b in books if b.title]
    items = await asyncio.gather(*(_with_cover(d) for d in items))
    try:
        return [db.create_book(d) for d in items]
    except db.IsbnError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/books/{book_id}")
def get_book(book_id: int):
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(404, "Book not found")
    return book


@app.put("/api/books/{book_id}")
async def update_book(book_id: int, book: BookIn):
    existing = db.get_book(book_id)
    if not existing:
        raise HTTPException(404, "Book not found")
    data = book.model_dump(exclude_unset=True)
    if "title" in data and not (data["title"] or "").strip():
        raise HTTPException(422, "Title is required")
    try:
        return db.update_book(book_id, await _with_cover(data, existing))
    except db.IsbnError as e:
        raise HTTPException(422, str(e)) from e


@app.delete("/api/books/{book_id}")
def delete_book(book_id: int):
    book = db.delete_book(book_id)
    if not book:
        raise HTTPException(404, "Book not found")
    lookup.delete_cover(book.get("cover_file", ""))
    return {"deleted": book_id}


@app.post("/api/books/{book_id}/cover")
async def upload_cover(book_id: int, image: UploadFile = File(...)):
    existing = db.get_book(book_id)
    if not existing:
        raise HTTPException(404, "Book not found")
    try:
        name = await asyncio.to_thread(lookup.save_uploaded_cover, await _read_upload(image))
    except Exception as e:
        raise HTTPException(400, f"Could not read image: {e}") from e
    lookup.delete_cover(existing.get("cover_file", ""))
    return db.update_book(book_id, {"cover_file": name, "cover_url": ""})


# ---------- metadata lookup ----------

@app.get("/api/isbn/{isbn}")
async def by_isbn(isbn: str):
    """Barcode flow: is this ISBN valid, do we own it, and what is it?"""
    clean = db.clean_isbn(isbn)
    if not db.valid_isbn(clean):
        raise HTTPException(422, "That doesn't look like a valid ISBN")
    i13, i10 = db.normalize_isbns(clean, None)
    meta = await lookup.lookup_isbn(clean)
    book = meta or {"title": "", "authors": "", "isbn13": i13, "isbn10": i10, "cover_url": "", "source": ""}
    book.setdefault("categories", [])
    return {"book": book, "found": bool(meta), **db.match_for_scan(book["title"], book["authors"], i13, i10)}


class ApplyIsbn(BaseModel):
    isbn: str


# Edition-specific fields: a barcode is authoritative for the physical copy, so these are overwritten.
EDITION_FIELDS = ("isbn13", "isbn10", "publisher", "published_year", "page_count")
# Everything else is only filled in when blank, so hand-entered details are never clobbered.
BLANK_FILL_FIELDS = ("subtitle", "authors", "description")


@app.post("/api/books/{book_id}/apply-isbn")
async def apply_isbn(book_id: int, body: ApplyIsbn):
    """Update an existing record from a scanned barcode."""
    existing = db.get_book(book_id)
    if not existing:
        raise HTTPException(404, "Book not found")
    clean = db.clean_isbn(body.isbn)
    if not db.valid_isbn(clean):
        raise HTTPException(422, "That doesn't look like a valid ISBN")
    i13, i10 = db.normalize_isbns(clean, None)
    meta = await lookup.lookup_isbn(clean) or {}
    changes: dict = {"isbn13": i13, "isbn10": i10}
    for k in EDITION_FIELDS[2:]:
        if meta.get(k):
            changes[k] = meta[k]
    for k in BLANK_FILL_FIELDS:
        if meta.get(k) and not existing.get(k):
            changes[k] = meta[k]
    # Keep a cover the user uploaded themselves; replace one that came from the web or is missing.
    has_own_cover = existing.get("cover_file") and not existing.get("cover_url")
    if meta.get("cover_url") and not has_own_cover:
        changes["cover_url"] = meta["cover_url"]
    return db.update_book(book_id, await _with_cover(changes, existing))


@app.get("/api/lookup")
async def lookup_books(q: str):
    q = q.strip()
    if not q:
        return []
    return await lookup.lookup_query(q)


# ---------- export ----------

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", chr(9), chr(13))


def _csv_cell(value):
    """Stop spreadsheets from running a cell as a formula (CSV injection)."""
    if value is None:
        return ""
    if isinstance(value, str) and value[:1] in CSV_FORMULA_PREFIXES:
        return "'" + value
    return value


@app.get("/api/export.csv")
def export_csv():
    books = db.list_books(sort="title", limit=1_000_000)
    cols = ["id", *[f for f in db.FIELDS if f != "cover_file"], "created_at"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for b in books:
        w.writerow([_csv_cell(",".join(b[c]) if c == "tags" else b[c]) for c in cols])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=bookshelf.csv"})


# ---------- static ----------

db.COVERS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/covers", StaticFiles(directory=db.COVERS_DIR), name="covers")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return FileResponse(STATIC / "index.html")


def run() -> None:
    import uvicorn

    host = os.environ.get("BOOKSHELF_HOST", "127.0.0.1")
    port = int(os.environ.get("BOOKSHELF_PORT", "8765"))
    uvicorn.run("app.main:app", host=host, port=port)
