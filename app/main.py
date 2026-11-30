"""Bookshelf: a small home-library app. Run with `uv run bookshelf`."""

from __future__ import annotations

import asyncio
import csv
import io
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field, field_validator  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from . import backup, db, lookup  # noqa: E402
from . import releases as releases_mod  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
OWNERS = [o.strip() for o in os.environ.get("BOOKSHELF_OWNERS", "Me,Spouse,Shared").split(",") if o.strip()]
FORMATS = ["Hardcover", "Paperback", "Mass market", "Box set", "Ebook", "Audiobook"]
MAX_UPLOAD = 25 * 1024 * 1024

def setup_logging() -> Path:
    """A rotating log in data/logs/ (1 MB x 3): the autostarted app has no window to print to (B58)."""
    import logging
    from logging.handlers import RotatingFileHandler

    log_dir = db.DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "bookshelf.log"
    logger = logging.getLogger("bookshelf")
    logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) and h.baseFilename == str(path) for h in logger.handlers):
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
    return path


db.init()
LOG_PATH = setup_logging()


class ErrorOut(BaseModel):
    """Every error from the API has this one shape."""
    detail: str
    code: str


class BookOut(BaseModel):
    """A book as the API returns it. Extra keys (isbn_warning, loan) pass through."""
    model_config = ConfigDict(extra="allow")

    id: int
    title: str
    subtitle: str = ""
    authors: str = ""
    isbn13: str = ""
    isbn10: str = ""
    publisher: str = ""
    published_year: str = ""
    series: str = ""
    series_number: str = ""
    edition: str = ""
    format: str = ""
    page_count: int | None = None
    description: str = ""
    owner: str = ""
    location: str = ""
    tags: list[str] = []
    notes: str = ""
    cover_url: str = ""
    cover: str = ""
    copies: int = 1
    read_at: str = ""
    created_at: str = ""
    updated_at: str = ""


ERROR_RESPONSES = {404: {"model": ErrorOut}, 422: {"model": ErrorOut}}
CODES = {400: "bad_request", 404: "not_found", 409: "conflict", 413: "too_large", 422: "invalid"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(releases_mod.run_forever()) if releases_mod.enabled() else None
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(title="Bookshelf", lifespan=lifespan, responses=ERROR_RESPONSES)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Anything we did not plan for: write it to the log, tell the client plainly."""
    import logging

    logging.getLogger("bookshelf").exception("unhandled error on %s %s", request.method, request.url.path)
    detail = "Something went wrong on the server. It was written to the log."
    return JSONResponse({"detail": detail, "code": "server_error"}, 500)


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, exc: StarletteHTTPException):
    """One error shape for the whole API: {"detail": "...", "code": "not_found"}."""
    detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse({"detail": detail, "code": CODES.get(exc.status_code, "error")}, exc.status_code,
                        headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    """Turn pydantic's list of problems into one sentence a person can read."""
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(x) for x in first.get("loc", ()) if x not in ("body", "query", "path"))
    message = str(first.get("msg", "Invalid request")).removeprefix("Value error, ")
    return JSONResponse({"detail": f"{field}: {message}" if field else message, "code": "invalid"}, 422)
app.add_middleware(GZipMiddleware, minimum_size=1000)


# Scripts, connections and frames are locked to this app. Inline style attributes are still allowed (about 70 of them
# build the layout); inline <script> and event-handler attributes are not. Covers may come from any https site.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
       "img-src 'self' data: blob: https:; media-src 'self' blob:; connect-src 'self'; worker-src 'self'; "
       "manifest-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    return resp


@app.middleware("http")
async def cache_headers(request: Request, call_next):
    """Covers never change under a given name; the app shell must always be revalidated so updates arrive."""
    resp = await call_next(request)
    path = request.url.path
    if resp.status_code == 200 and "cache-control" not in resp.headers:
        if path.startswith("/covers/"):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif not path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-cache"
    return resp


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
    price: str | None = None
    purchased_at: str | None = None
    purchased_from: str | None = None
    condition: str | None = None
    signed: bool | None = None
    first_printing: bool | None = None

    @field_validator("price")
    @classmethod
    def _check_price(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return v
        try:
            return db._clean_price(v)
        except ValueError as e:
            raise ValueError(str(e)) from e

    @field_validator("purchased_at")
    @classmethod
    def _check_purchased_at(cls, v: str | None) -> str | None:
        v = (v or "").strip() if v is not None else None
        if v:
            try:
                date.fromisoformat(v)
            except ValueError as e:
                raise ValueError("purchased_at must be a date like 2026-11-15") from e
        return v

    @field_validator("condition")
    @classmethod
    def _check_condition(cls, v: str | None) -> str | None:
        if v and v not in db.CONDITIONS:
            raise ValueError(f"condition must be one of: {', '.join(db.CONDITIONS)}")
        return v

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
    stats = {k: list(v) if isinstance(v, list) else v for k, v in db.summary().items()}
    stats["owners"] = list(dict.fromkeys([*OWNERS, *stats["owners"]]))
    year = date.today().year
    return {"formats": FORMATS, "conditions": db.CONDITIONS, "wishes": len(db.list_wishes()), "backup": backup.status(),
            "releases": len(db.list_releases()), "lent": len(db.lent_out()), "goal": db.yearly_goal(), "year": year,
            "read_this_year": db.read_in_year(year), **stats}


class WishIn(BaseModel):
    title: str
    authors: str = ""
    isbn13: str = ""
    isbn10: str = ""
    format: str = ""
    wanted_by: str = ""
    notes: str = ""
    cover_url: str = ""


class BuyIn(BaseModel):
    owner: str = ""


@app.get("/api/wishes")
def wishes():
    return db.list_wishes()


@app.post("/api/wishes", status_code=201)
def add_wish(w: WishIn):
    try:
        return db.add_wish(w.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/wishes/share.txt")
def share_wishes():
    return Response(db.wishlist_text(), media_type="text/plain; charset=utf-8")


@app.delete("/api/wishes/{wish_id}")
def delete_wish(wish_id: int):
    if not db.delete_wish(wish_id):
        raise HTTPException(404, "Wish not found")
    return {"ok": True}


@app.post("/api/wishes/{wish_id}/buy")
async def buy_wish(wish_id: int, body: BuyIn | None = None):
    """Bought it: the wish becomes a library book, details kept, cover cached."""
    book = db.buy_wish(wish_id, body.owner if body else "")
    if not book:
        raise HTTPException(404, "Wish not found")
    if book.get("cover_url") and not book.get("cover_file"):
        data = await _with_cover({"cover_url": book["cover_url"]}, book)
        if data.get("cover_file"):
            book = db.update_book(book["id"], {"cover_file": data["cover_file"]}) or book
    return book


@app.get("/api/series")
def series(name: str):
    found = db.series_summary(name)
    if not found:
        raise HTTPException(404, "No such series")
    return found


class SeriesTotal(BaseModel):
    name: str
    total: int = Field(ge=0, le=1000)


@app.put("/api/series")
def set_series(body: SeriesTotal):
    if not db.series_summary(body.name):
        raise HTTPException(404, "No such series")
    db.set_series_total(body.name, body.total)
    return db.series_summary(body.name)


def _owns_sentence(q: str) -> str:
    """One plain-text line answering "do we own it?", for Siri Shortcuts and other tools (B42)."""
    q = (q or "").strip()
    if not q:
        return "Tell me a title or an ISBN."
    res = db.search(q, 3)

    def name(b):
        return f"{b['title']}" + (f" by {b['authors']}" if b["authors"] else "")

    if res["owned"]:
        b = res["owned"][0]
        who = f" ({b['owner']}'s copy)" if b["owner"] else ""
        more = f" and {len(res['owned']) - 1} more" if len(res["owned"]) > 1 else ""
        return f"Yes, you own {name(b)}{who}{more}."
    wish = f" It is on your wishlist ({res['wishes'][0]['wanted_by'] or 'someone'} wants it)." if res["wishes"] else ""
    if res["similar"]:
        return f"Not exactly. Did you mean {name(res['similar'][0])}?{wish}"
    return f"No, that is not in your library.{wish}"


@app.get("/api/owns")
def owns(q: str = ""):
    """Plain text, one line. Built for an iPhone Shortcut: ask for a title or ISBN, speak the answer."""
    return Response(_owns_sentence(q), media_type="text/plain; charset=utf-8")


@app.get("/share")
def share(title: str = "", text: str = "", url: str = ""):
    """Share target: a bookstore page shared to the app opens a search for its title."""
    from urllib.parse import quote

    guess = re.sub(r"https?://\S+", "", title or text).strip(" -–—|:\n")
    guess = re.split(r"\s+(?:by|-|–|—|\|)\s+", guess, maxsplit=1)[0].strip()[:120]
    return RedirectResponse(f"/#/?q={quote(guess)}" if guess else "/", status_code=303)


@app.get("/api/releases")
def releases():
    return db.list_releases()


@app.post("/api/releases/check")
async def check_releases():
    """Look for new releases now instead of waiting for the weekly check."""
    return {"found": await releases_mod.check()}


@app.post("/api/releases/{release_id}/dismiss")
def dismiss_release(release_id: int):
    if not db.set_release_status(release_id, "dismissed"):
        raise HTTPException(404, "Suggestion not found")
    return {"ok": True}


@app.post("/api/releases/{release_id}/wish", status_code=201)
def wish_release(release_id: int):
    """Move a suggestion onto the wishlist (B29)."""
    rel = db.set_release_status(release_id, "wished")
    if not rel:
        raise HTTPException(404, "Suggestion not found")
    return db.add_wish({"title": rel["title"], "authors": rel["author"], "cover_url": rel["cover_url"]})


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("bookshelf")
    except PackageNotFoundError:
        return "dev"


STARTED_AT = time.time()


@app.get("/api/health")
def health():
    """For a quick check (or a monitor): is the database readable, when was the last backup, which version."""
    try:
        books = db.count_books()
        db_state = "ok"
    except Exception as e:  # noqa: BLE001 - this endpoint exists to report exactly this
        books, db_state = None, f"error: {e}"
    return {"ok": db_state == "ok", "database": db_state, "books": books, "backup": backup.status(),
            "version": _version(), "uptime_seconds": int(time.time() - STARTED_AT)}


@app.get("/api/backup-status")
def backup_status():
    return backup.status()


@app.get("/api/stats")
def stats():
    return {**db.stats(), "this_year": date.today().year}


@app.get("/api/year/{year}")
def year_review(year: int):
    if not 1000 <= year <= 9999:
        raise HTTPException(422, "year must have four digits")
    return db.year_review(year)


class Goal(BaseModel):
    goal: int = Field(ge=0, le=1000)


@app.put("/api/goal")
def set_goal(body: Goal):
    db.set_setting("yearly_goal", str(body.goal))
    return {"goal": body.goal}


@app.get("/api/snapshot")
def snapshot():
    """Compact library copy the browser keeps for searching when there is no signal."""
    return db.snapshot()


@app.get("/api/search")
def search(q: str = "", limit: int = 25):
    return db.search(q, min(limit, 100))


@app.get("/api/duplicates")
def duplicates(title: str = "", authors: str = "", isbn13: str = "", isbn10: str = ""):
    """Duplicate warning for the Add form: same edition vs a different edition you also own."""
    if not title.strip() and not (isbn13 or isbn10):
        return {"duplicates": [], "other_editions": []}
    return db.duplicates(title, authors, isbn13, isbn10)


@app.get("/api/books", response_model=list[BookOut])
def list_books(response: Response, owner: str = "", tag: str = "", location: str = "", sort: str = "recent",
               limit: int = 500, offset: int = 0, missing_isbn: bool = False, read: str = "", q: str = "",
               format: str = "", no_cover: bool = False,  # noqa: A002 - query parameter name
               signed: bool = False, first_printing: bool = False, condition: str = "", min_pages: int = 0,
               max_pages: int = 0):
    """One page of books. The real number of matches (not just this page) is in X-Total-Count."""
    response.headers["X-Total-Count"] = str(
        db.count_books(owner, tag, location, missing_isbn, read, q, format, no_cover, signed, first_printing,
                       condition, min_pages, max_pages))
    return db.list_books(owner, tag, location, sort, max(1, min(limit, 2000)), max(0, offset), missing_isbn, read,
                         q, format, no_cover, signed, first_printing, condition, min_pages, max_pages)


@app.get("/api/random")
def random_book(owner: str = "", tag: str = "", format: str = "",  # noqa: A002 - query parameter name
                min_pages: int = 0, max_pages: int = 0):
    """What should I read next? An unread book you own, optionally narrowed down."""
    book = db.random_unread(owner, tag, format, min_pages, max_pages)
    if not book:
        raise HTTPException(404, "No unread book matches")
    return book


@app.post("/api/books", status_code=201, response_model=BookOut)
async def create_book(book: BookIn):
    data = book.model_dump(exclude_none=True)
    if not data.get("title"):
        raise HTTPException(422, "Title is required")
    try:
        return db.create_book(await _with_cover(data))
    except db.IsbnError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/books/{book_id}", response_model=BookOut)
def get_book(book_id: int):
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(404, "Book not found")
    return {**book, "loan": db.open_loan(book_id)}


class LendIn(BaseModel):
    borrower: str
    lent_at: str = ""
    note: str = ""

    @field_validator("lent_at")
    @classmethod
    def _check_date(cls, v: str) -> str:
        if v:
            try:
                date.fromisoformat(v)
            except ValueError as e:
                raise ValueError("lent_at must be a date like 2026-11-15") from e
        return v


@app.post("/api/books/{book_id}/lend", status_code=201)
def lend(book_id: int, body: LendIn):
    if not db.get_book(book_id):
        raise HTTPException(404, "Book not found")
    try:
        return db.lend_book(book_id, body.borrower, body.lent_at, body.note)
    except ValueError as e:
        raise HTTPException(409 if "already" in str(e) else 422, str(e)) from e


@app.post("/api/loans/{loan_id}/return")
def return_loan(loan_id: int):
    loan = db.return_loan(loan_id)
    if not loan:
        raise HTTPException(404, "Loan not found")
    return loan


@app.get("/api/loans")
def loans():
    return {"lent": db.lent_out(), "borrowers": db.borrowers(), "weeks": db.LOAN_WEEKS}


@app.put("/api/books/{book_id}", response_model=BookOut)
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
    # Already in the library: answer from it at once, without waiting on any online lookup (B13).
    own = db.match_for_scan("", "", i13, i10)["exact"]
    if own:
        o = own[0]
        book = {**lookup.BLANK_BOOK, "title": o["title"], "subtitle": o["subtitle"], "authors": o["authors"],
                "isbn13": i13, "isbn10": i10, "publisher": o["publisher"], "published_year": o["published_year"],
                "page_count": o["page_count"], "description": o["description"], "cover_url": o["cover_url"],
                "source": "Your library"}
        match = db.match_for_scan(o["title"], o["authors"], i13, i10)
        return {"book": book, "found": True, **_scan_wishes(book, i13, i10), **_scan_series(match), **match}
    meta = await lookup.lookup_isbn(clean)
    book = meta or {"title": "", "authors": "", "isbn13": i13, "isbn10": i10, "cover_url": "", "source": ""}
    book.setdefault("categories", [])
    match = db.match_for_scan(book["title"], book["authors"], i13, i10)
    return {"book": book, "found": bool(meta), **_scan_wishes(book, i13, i10), **_scan_series(match), **match}


def _scan_series(match: dict, number_hint: str = "") -> dict:
    """If the scanned book is (or may be) a record in a series, say what we own of it: "you own #1–#3, this is #4"."""
    owned = (match["exact"] or match["candidates"] or [None])[0]
    if not owned or not owned.get("series"):
        return {"series": None}
    info = db.series_summary(owned["series"])
    return {"series": {"name": info["name"], "owned_text": info["owned_text"], "total": info["total"],
                       "this": owned["series_number"]}} if info else {"series": None}


def _scan_wishes(book: dict, i13: str, i10: str) -> dict:
    """Wishes this barcode is for; an "upgrade" when it wants a format and we own the title in another edition."""
    wishes = db.find_wishes(book["title"], book["authors"], i13, i10)
    owns_another = bool(db.match_for_scan(book["title"], book["authors"], i13, i10)["other_editions"])
    return {"wishes": wishes, "upgrade": owns_another and any(w["format"] for w in wishes)}


class ApplyIsbn(BaseModel):
    isbn: str
    # Which of the previewed changes to apply ("isbn", "publisher", ...); None means all of them.
    fields: list[str] | None = None


# Edition-specific fields: a barcode is authoritative for the physical copy, so these are overwritten.
EDITION_FIELDS = ("publisher", "published_year", "page_count")
# Everything else is only filled in when blank, so hand-entered details are never clobbered.
BLANK_FILL_FIELDS = ("subtitle", "authors", "description")
SCAN_LABELS = {"isbn": "ISBN", "publisher": "Publisher", "published_year": "Year", "page_count": "Pages",
               "subtitle": "Subtitle", "authors": "Authors", "description": "Description",
               "cover_url": "Cover image"}


def _scan_changes(existing: dict, meta: dict, i13: str, i10: str) -> dict:
    """What a scan would write to an existing record (owner rule 4), as {field: value}."""
    changes: dict = {"isbn13": i13, "isbn10": i10}
    for k in EDITION_FIELDS:
        if meta.get(k):
            changes[k] = meta[k]
    for k in BLANK_FILL_FIELDS:
        if meta.get(k) and not existing.get(k):
            changes[k] = meta[k]
    # Keep a cover the user uploaded themselves; replace one that came from the web or is missing.
    has_own_cover = existing.get("cover_file") and not existing.get("cover_url")
    if meta.get("cover_url") and not has_own_cover:
        changes["cover_url"] = meta["cover_url"]
    return changes


def _preview(existing: dict, changes: dict) -> list[dict]:
    """The changes that would actually alter the record, one row per user-facing field."""
    rows = []
    if (changes["isbn13"], changes["isbn10"]) != (existing["isbn13"], existing["isbn10"]):
        rows.append({"field": "isbn", "old": existing["isbn13"] or existing["isbn10"], "new": changes["isbn13"]})
    for k, new in changes.items():
        if k in ("isbn13", "isbn10"):
            continue
        old = existing.get(k)
        if str(old if old is not None else "") != str(new):
            rows.append({"field": k, "old": old if old is not None else "", "new": new})
    for r in rows:
        r["label"] = SCAN_LABELS[r["field"]]
    return rows


async def _scan_plan(book_id: int, isbn: str) -> tuple[dict, dict, bool]:
    existing = db.get_book(book_id)
    if not existing:
        raise HTTPException(404, "Book not found")
    clean = db.clean_isbn(isbn)
    if not db.valid_isbn(clean):
        raise HTTPException(422, "That doesn't look like a valid ISBN")
    i13, i10 = db.normalize_isbns(clean, None)
    meta = await lookup.lookup_isbn(clean)
    return existing, _scan_changes(existing, meta or {}, i13, i10), bool(meta)


@app.post("/api/books/{book_id}/apply-isbn/preview")
async def preview_apply_isbn(book_id: int, body: ApplyIsbn):
    """What scanning this barcode would change on the record (old -> new), so the user can untick fields."""
    existing, changes, found = await _scan_plan(book_id, body.isbn)
    return {"found": found, "changes": _preview(existing, changes)}


@app.post("/api/books/{book_id}/apply-isbn")
async def apply_isbn(book_id: int, body: ApplyIsbn):
    """Update an existing record from a scanned barcode."""
    existing, changes, _found = await _scan_plan(book_id, body.isbn)
    if body.fields is not None:
        wanted = set(body.fields)
        if "isbn" not in wanted:
            changes.pop("isbn13", None)
            changes.pop("isbn10", None)
        changes = {k: v for k, v in changes.items() if k in wanted or k in ("isbn13", "isbn10")}
    try:
        return db.update_book(book_id, await _with_cover(changes, existing))
    except db.IsbnError as e:
        raise HTTPException(422, str(e)) from e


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


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "icon-192.png", media_type="image/png")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return FileResponse(STATIC / "index.html")


def run() -> None:
    import logging

    import uvicorn

    host = os.environ.get("BOOKSHELF_HOST", "127.0.0.1")
    port = int(os.environ.get("BOOKSHELF_PORT", "8765"))
    logging.getLogger("bookshelf").info("starting on %s:%s (data: %s)", host, port, db.DATA_DIR)
    uvicorn.run("app.main:app", host=host, port=port)
