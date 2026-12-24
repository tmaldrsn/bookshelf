"""Bookshelf: a small home-library app. Run with `uv run bookshelf`."""

from __future__ import annotations

import asyncio
import csv
import io
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, field_validator  # noqa: E402

from . import db, importer, lookup  # noqa: E402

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
    copies: int | None = None
    read_at: str | None = None   # YYYY-MM-DD, or "" for unread

    @field_validator("read_at")
    @classmethod
    def _check_read_at(cls, v: str | None) -> str | None:
        v = (v or "").strip() if v is not None else None
        if v:
            try:
                date.fromisoformat(v)
            except ValueError as e:
                raise ValueError("read_at must be a date like 2026-11-15") from e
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
def search(q: str = "", limit: int = 25, elsewhere: bool = False):
    """Books we own that match, or with elsewhere=true the ones with the words in their notes, tags or edition."""
    return (db.search_elsewhere if elsewhere else db.search)(q, min(limit, 100))


@app.get("/api/books")
def list_books(owner: str = "", tag: str = "", location: str = "", sort: str = "recent",
               limit: int = 500, offset: int = 0, missing_isbn: bool = False, read: str = ""):
    return db.list_books(owner, tag, location, sort, min(limit, 2000), offset, missing_isbn, read)


_adding: dict[str, asyncio.Task] = {}  # the latest additions by Idempotency-Key


@app.post("/api/books", status_code=201)
async def create_book(book: BookIn, idempotency_key: str = Header("")):
    """With an Idempotency-Key, trying again after a lost answer returns the book that was already added."""
    data = book.model_dump(exclude_none=True)
    if not data.get("title"):
        raise HTTPException(422, "Title is required")

    async def add() -> dict:
        return db.create_book(await _with_cover(data))

    if not idempotency_key:
        return await add()
    task = _adding.get(idempotency_key)
    if task is None:
        task = _adding[idempotency_key] = asyncio.create_task(add())
        while len(_adding) > 100:
            _adding.pop(next(iter(_adding)))
    try:
        return await asyncio.shield(task)
    except Exception:
        _adding.pop(idempotency_key, None)  # nothing was added, so the next try is a new one
        raise


@app.post("/api/books/bulk", status_code=201)
async def create_books(books: list[BookIn]):
    items = [b.model_dump(exclude_none=True) for b in books if b.title]
    items = await asyncio.gather(*(_with_cover(d) for d in items))
    return [db.create_book(d) for d in items]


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
    return db.update_book(book_id, await _with_cover(data, existing))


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
    online = True
    try:
        meta = await lookup.lookup_isbn(clean)
    except lookup.Unavailable:
        meta, online = None, False
    book = meta or {"title": "", "authors": "", "isbn13": i13, "isbn10": i10, "cover_url": "", "source": ""}
    book.setdefault("categories", [])
    # Without a title, books that have no ISBN yet can't be compared: the app has to know how many that are.
    return {"book": book, "found": bool(meta), "online": online, "unscanned": db.count_missing_isbn(),
            **db.match_for_scan(book["title"], book["authors"], i13, i10, book.get("subtitle", ""))}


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
    try:
        meta = await lookup.lookup_isbn(clean) or {}
    except lookup.Unavailable:
        meta = {}  # the ISBN itself is worth keeping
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
    return {**db.update_book(book_id, await _with_cover(changes, existing)), "details_found": bool(meta)}


@app.get("/api/lookup")
async def lookup_books(q: str):
    q = q.strip()
    if not q:
        return []
    try:
        return await lookup.lookup_query(q)
    except lookup.Unavailable as e:
        raise HTTPException(503, f"{e}. Fill in the form by hand, or try again later.") from e


# ---------- import ----------

@app.post("/api/import")
async def import_books(file: UploadFile = File(...), dry_run: bool = Form(True),
                       enrich: bool = Form(False), owner: str = Form("")):
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "File too large (25 MB max)")
    try:
        text, is_json = importer.decode(data), (file.filename or "").lower().endswith(".json")
        rows, unused = importer.parse_rows(text, is_json), importer.unused_columns(text, is_json)
    except ValueError as e:
        raise HTTPException(400, f"Could not read file: {e}") from e
    if not rows:
        raise HTTPException(400, "No rows found. CSV needs a header row with at least a title column.")
    if not any(r.get("title") for r in rows):
        raise HTTPException(400, "No title column found.")
    try:
        stats = await importer.import_rows(rows, enrich=enrich, dry_run=dry_run, owner=owner.strip())
    except lookup.Unavailable as e:
        raise HTTPException(503, f"{e}. Import the same file again later to continue.") from e
    if note := importer.encoding_note(data):
        stats["warnings"].insert(0, note)
    return {"rows": len(rows), "dry_run": dry_run, "unused_columns": unused, **stats}


# ---------- export ----------

@app.get("/api/export.csv")
def export_csv():
    books = db.list_books(sort="title", limit=1_000_000)
    cols = ["id", *[f for f in db.FIELDS if f != "cover_file"], "created_at"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for b in books:
        w.writerow([",".join(b[c]) if c == "tags" else (b[c] if b[c] is not None else "") for c in cols])
    return StreamingResponse(iter([buf.getvalue().encode("utf-8-sig")]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=bookshelf.csv"})


# ---------- static ----------

db.COVERS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/covers", StaticFiles(directory=db.COVERS_DIR), name="covers")

# Browsers may keep these files but have to ask each time whether they're current. Without it a phone goes on with the
# old app for hours or days after an update.
ALWAYS_CHECK = {"Cache-Control": "no-cache"}


class AppFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(ALWAYS_CHECK)
        return response


app.mount("/static", AppFiles(directory=STATIC), name="static")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json", headers=ALWAYS_CHECK)


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers=ALWAYS_CHECK)


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return FileResponse(STATIC / "index.html", headers=ALWAYS_CHECK)


def run() -> None:
    import uvicorn

    host = os.environ.get("BOOKSHELF_HOST", "127.0.0.1")
    port = int(os.environ.get("BOOKSHELF_PORT", "8765"))
    uvicorn.run("app.main:app", host=host, port=port)
