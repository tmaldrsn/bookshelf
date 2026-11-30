"""SQLite storage with an FTS5 index for fast, typo-tolerant title/author search."""

from __future__ import annotations

import difflib
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("BOOKSHELF_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
COVERS_DIR = DATA_DIR / "covers"
DB_PATH = DATA_DIR / "bookshelf.db"

# Columns the API reads/writes (besides id and timestamps).
FIELDS = [
    "title", "subtitle", "authors", "isbn13", "isbn10", "publisher", "published_year",
    "series", "series_number", "edition", "format", "page_count", "description",
    "owner", "location", "tags", "notes", "cover_url", "cover_file", "copies", "read_at",
    "price", "purchased_at", "purchased_from", "condition", "signed", "first_printing",
]
CONDITIONS = ["New", "Like new", "Very good", "Good", "Fair", "Poor"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id             INTEGER PRIMARY KEY,
    title          TEXT NOT NULL,
    subtitle       TEXT NOT NULL DEFAULT '',
    authors        TEXT NOT NULL DEFAULT '',
    isbn13         TEXT NOT NULL DEFAULT '',
    isbn10         TEXT NOT NULL DEFAULT '',
    publisher      TEXT NOT NULL DEFAULT '',
    published_year TEXT NOT NULL DEFAULT '',
    series         TEXT NOT NULL DEFAULT '',
    series_number  TEXT NOT NULL DEFAULT '',
    edition        TEXT NOT NULL DEFAULT '',   -- special edition details
    format         TEXT NOT NULL DEFAULT '',
    page_count     INTEGER,
    description    TEXT NOT NULL DEFAULT '',
    owner          TEXT NOT NULL DEFAULT '',
    location       TEXT NOT NULL DEFAULT '',
    tags           TEXT NOT NULL DEFAULT '',   -- comma separated
    notes          TEXT NOT NULL DEFAULT '',
    cover_url      TEXT NOT NULL DEFAULT '',   -- where the cover came from
    cover_file     TEXT NOT NULL DEFAULT '',   -- cached file in data/covers
    copies         INTEGER NOT NULL DEFAULT 1,
    read_at        TEXT NOT NULL DEFAULT '',   -- YYYY-MM-DD finished reading; '' = unread
    price          TEXT NOT NULL DEFAULT '',   -- what it cost, a number like 12.99
    purchased_at   TEXT NOT NULL DEFAULT '',   -- YYYY-MM-DD
    purchased_from TEXT NOT NULL DEFAULT '',
    condition      TEXT NOT NULL DEFAULT '',
    signed         INTEGER NOT NULL DEFAULT 0,
    first_printing INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_books_isbn13 ON books(isbn13);
CREATE INDEX IF NOT EXISTS idx_books_isbn10 ON books(isbn10);

-- Standalone FTS index keyed by book id; kept in sync from Python.
CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
    title, subtitle, authors, series, isbn, tags, publisher, edition, notes,
    tokenize = 'unicode61 remove_diacritics 2'
);

-- Books someone wants but nobody owns yet (B29). Deliberately not in `books`: a wish is never "owned".
CREATE TABLE IF NOT EXISTS wishes (
    id         INTEGER PRIMARY KEY,
    title      TEXT NOT NULL,
    authors    TEXT NOT NULL DEFAULT '',
    isbn13     TEXT NOT NULL DEFAULT '',
    isbn10     TEXT NOT NULL DEFAULT '',
    format     TEXT NOT NULL DEFAULT '',   -- the format wanted, e.g. Hardcover
    wanted_by  TEXT NOT NULL DEFAULT '',   -- an owner name
    notes      TEXT NOT NULL DEFAULT '',
    cover_url  TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Who has borrowed what (B34). A row with no returned_at is a book that is out right now.
CREATE TABLE IF NOT EXISTS loans (
    id          INTEGER PRIMARY KEY,
    book_id     INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    borrower    TEXT NOT NULL,
    lent_at     TEXT NOT NULL,             -- YYYY-MM-DD
    returned_at TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_loans_book ON loans(book_id);

-- How many books a series has, when someone knows (B32). Keyed by the normalised series name.
CREATE TABLE IF NOT EXISTS series_info (
    key   TEXT PRIMARY KEY,
    total INTEGER NOT NULL
);

-- Suggested new books by authors you own (B48). status: new | dismissed | wished.
CREATE TABLE IF NOT EXISTS releases (
    id         INTEGER PRIMARY KEY,
    ol_key     TEXT NOT NULL UNIQUE,       -- Open Library work key, so a book is only ever suggested once
    title      TEXT NOT NULL,
    author     TEXT NOT NULL,
    year       TEXT NOT NULL DEFAULT '',
    cover_url  TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'new',
    found_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Small key/value settings, such as the yearly reading goal (B35).
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Online lookup results by ISBN, so a repeat scan never waits on the network (B13).
CREATE TABLE IF NOT EXISTS lookup_cache (
    isbn       TEXT PRIMARY KEY,
    body       TEXT NOT NULL,
    fetched_at REAL NOT NULL
);
"""

# bm25 weights, same order as the FTS columns above.
FTS_WEIGHTS = "10.0, 3.0, 6.0, 4.0, 10.0, 2.0, 1.0, 1.0, 1.0"


def init() -> None:
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Lightweight migration for databases created before a column existed.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)")}
        if "read_at" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN read_at TEXT NOT NULL DEFAULT ''")
        for col, decl in (("price", "TEXT NOT NULL DEFAULT ''"), ("purchased_at", "TEXT NOT NULL DEFAULT ''"),
                          ("purchased_from", "TEXT NOT NULL DEFAULT ''"), ("condition", "TEXT NOT NULL DEFAULT ''"),
                          ("signed", "INTEGER NOT NULL DEFAULT 0"), ("first_printing", "INTEGER NOT NULL DEFAULT 0")):
            if col not in cols:
                conn.execute(f"ALTER TABLE books ADD COLUMN {col} {decl}")
        for col in ("sort_title", "sort_author", "sort_series"):
            if col not in cols:
                conn.execute(f"ALTER TABLE books ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        # Books saved before the sort keys existed (or by an older copy of the app) get theirs now.
        for (book_id,) in conn.execute("SELECT id FROM books WHERE sort_title = '' AND title != ''").fetchall():
            _write_sort_keys(conn, book_id)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------- ISBN helpers ----------

def clean_isbn(value: str | None) -> str:
    return re.sub(r"[^0-9Xx]", "", value or "").upper()


def isbn10_to_13(isbn10: str) -> str:
    core = "978" + isbn10[:9]
    total = sum((1 if i % 2 == 0 else 3) * int(d) for i, d in enumerate(core))
    return core + str((10 - total % 10) % 10)


def isbn13_to_10(isbn13: str) -> str:
    if not isbn13.startswith("978"):
        return ""
    core = isbn13[3:12]
    total = sum((10 - i) * int(d) for i, d in enumerate(core))
    check = (11 - total % 11) % 11
    return core + ("X" if check == 10 else str(check))


def valid_isbn(isbn: str) -> bool:
    """Checksum validation for a cleaned ISBN-10 or ISBN-13."""
    if len(isbn) == 13 and isbn.isdigit():
        total = sum((1 if i % 2 == 0 else 3) * int(d) for i, d in enumerate(isbn[:12]))
        return (10 - total % 10) % 10 == int(isbn[12])
    if len(isbn) == 10 and isbn[:9].isdigit() and (isbn[9].isdigit() or isbn[9] == "X"):
        total = sum((10 - i) * int(d) for i, d in enumerate(isbn[:9]))
        total += 10 if isbn[9] == "X" else int(isbn[9])
        return total % 11 == 0
    return False


def normalize_isbns(isbn13: str | None, isbn10: str | None) -> tuple[str, str]:
    i13, i10 = clean_isbn(isbn13), clean_isbn(isbn10)
    # Accept either kind in either field.
    if len(i13) == 10 and not i10:
        i10, i13 = i13, ""
    if len(i10) == 13 and not i13:
        i13, i10 = i10, ""
    if len(i10) == 10 and not i13 and i10[:9].isdigit():
        i13 = isbn10_to_13(i10)
    if len(i13) == 13 and not i10 and i13.isdigit():
        i10 = isbn13_to_10(i13)
    return i13, i10


class IsbnError(ValueError):
    """An ISBN the user typed has a bad length or checksum."""


def _same_book(i13: str, i10: str) -> bool:
    return bool(i13 and i10) and i10[:9].isdigit() and isbn10_to_13(i10) == i13


def resolve_isbns(new13: str | None, new10: str | None,
                  old13: str | None = None, old10: str | None = None) -> tuple[str, str, str]:
    """Settle the ISBN-13 / ISBN-10 pair for a create or an update -> (isbn13, isbn10, warning).

    The two fields are kept separate. When only one of them changes, the other is re-derived from it
    (or cleared when it was cleared). When the user changes both and they don't belong to the same
    book, both are kept and a warning is returned. Changed values must pass the checksum; values that
    did not change are left alone so old records stay editable.
    """
    creating = old13 is None and old10 is None
    c13, c10 = clean_isbn(new13), clean_isbn(new10)
    # Either kind is accepted in either field.
    if len(c13) == 10 and (not c10 or len(c10) == 13):
        c13, c10 = c10, c13
    elif len(c10) == 13 and not c13:
        c13, c10 = c10, ""
    o13, o10 = clean_isbn(old13), clean_isbn(old10)
    junk13 = bool((new13 or "").strip()) and not c13   # something typed, but no digits in it
    junk10 = bool((new10 or "").strip()) and not c10
    changed13 = creating or c13 != o13 or junk13
    changed10 = creating or c10 != o10 or junk10
    if junk13:
        raise IsbnError(f"ISBN-13 “{new13}” is not valid. It needs 13 digits with a correct check digit.")
    if junk10:
        raise IsbnError(f"ISBN-10 “{new10}” is not valid. It needs 10 characters with a correct check digit.")
    if changed13 and c13 and not (len(c13) == 13 and valid_isbn(c13)):
        raise IsbnError(f"ISBN-13 “{new13}” is not valid. It needs 13 digits with a correct check digit.")
    if changed10 and c10 and not (len(c10) == 10 and valid_isbn(c10)):
        raise IsbnError(f"ISBN-10 “{new10}” is not valid. It needs 10 characters with a correct check digit.")

    warning = ""
    if changed13 and changed10:
        if c13 and c10:
            if not _same_book(c13, c10):
                warning = "The ISBN-13 and ISBN-10 don't belong to the same book. Both were kept; check them."
        elif c13:
            c10 = isbn13_to_10(c13)
        elif c10:
            c13 = isbn10_to_13(c10)
    elif changed13:
        c10 = isbn13_to_10(c13) if c13 else ""
    elif changed10:
        c13 = isbn10_to_13(c10) if c10 else ""
    return c13, c10, warning


# ---------- row <-> dict ----------

def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = [t for t in (d.get("tags") or "").split(",") if t]
    d["cover"] = f"/covers/{d['cover_file']}" if d.get("cover_file") else (d.get("cover_url") or "")
    return d


def _prepare(data: dict, existing: dict | None = None) -> dict:
    out = {k: data[k] for k in FIELDS if k in data}
    if "tags" in out:
        tags = out["tags"]
        if isinstance(tags, str):
            tags = tags.split(",")
        seen, clean = set(), []
        for t in tags:
            t = t.strip().lower()
            if t and t not in seen:
                seen.add(t)
                clean.append(t)
        out["tags"] = ",".join(clean)
    if "isbn13" in out or "isbn10" in out:
        old13 = old10 = None
        if existing is not None:
            old13, old10 = existing.get("isbn13", ""), existing.get("isbn10", "")
        # A field the caller did not send keeps its stored value.
        sent13 = out["isbn13"] if "isbn13" in out else (old13 or "")
        sent10 = out["isbn10"] if "isbn10" in out else (old10 or "")
        out["isbn13"], out["isbn10"], warning = resolve_isbns(sent13, sent10, old13, old10)
        if warning:
            out["_isbn_warning"] = warning
    for flag in ("signed", "first_printing"):
        if flag in out:
            v = out[flag]
            on = v.strip().lower() in ("1", "true", "yes", "y", "x") if isinstance(v, str) else bool(v)
            out[flag] = 1 if on else 0
    if out.get("price"):
        out["price"] = _clean_price(out["price"])
    for k, v in list(out.items()):
        if v is None and k not in ("page_count",):
            out[k] = ""
        elif isinstance(v, str):
            out[k] = v.strip()
    return out


_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md"}
LAST = "\uffff"   # sorts after everything: books with no author or no series go to the end


def _first_author(authors: str) -> str:
    """The first author as "Given Surname". Accepts "Tolkien, J.R.R." as well as "A B, C D & E F"."""
    authors = (authors or "").strip()
    if not authors:
        return ""
    first = re.split(r"\s*(?:;|&|\band\b)\s*", authors, maxsplit=1)[0]
    parts = [p.strip() for p in first.split(",") if p.strip()]
    # One word before the comma and a given name after it ("Tolkien, J.R.R.") is "Surname, Given".
    if len(parts) == 2 and len(parts[0].split()) == 1 and parts[1].split()[0].lower().strip(".") not in _NAME_SUFFIXES:
        return f"{parts[1]} {parts[0]}"
    return parts[0] if parts else ""


def author_sort_key(authors: str) -> str:
    """Surname first, so Zack Adams sorts before Aaron Zeller."""
    name = _tokens(_first_author(authors))
    while len(name) > 1 and name[-1] in _NAME_SUFFIXES:
        name.pop()
    return " ".join([name[-1], *name[:-1]]) if name else LAST


def title_sort_key(title: str) -> str:
    return " ".join(_drop_article(_tokens(title)))


def series_sort_key(series: str, number: str) -> str:
    name = " ".join(_tokens(series))
    if not name:
        return LAST
    num = re.search(r"\d+(?:\.\d+)?", number or "")
    return f"{name}\x00{float(num.group()):012.2f}" if num else f"{name}\x00{'9' * 12}"


def _write_sort_keys(conn: sqlite3.Connection, book_id: int) -> None:
    r = conn.execute("SELECT title, authors, series, series_number FROM books WHERE id = ?", (book_id,)).fetchone()
    if r:
        conn.execute("UPDATE books SET sort_title = ?, sort_author = ?, sort_series = ? WHERE id = ?",
                     (title_sort_key(r["title"]), author_sort_key(r["authors"]),
                      series_sort_key(r["series"], r["series_number"]), book_id))


def _clean_price(value) -> str:
    """"12,99", "$12.99" and 12.99 all become "12.99". Anything that is not a non-negative number raises ValueError."""
    text = re.sub(r"[^\d.,-]", "", str(value)).replace(",", ".")
    try:
        amount = float(text)
    except ValueError:
        raise ValueError("price must be a number like 12.99") from None
    if amount < 0:
        raise ValueError("price can't be negative")
    return f"{amount:.2f}"


def _sync_fts(conn: sqlite3.Connection, book_id: int) -> None:
    conn.execute("DELETE FROM books_fts WHERE rowid = ?", (book_id,))
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if not row:
        return
    conn.execute(
        "INSERT INTO books_fts(rowid, title, subtitle, authors, series, isbn, tags, publisher, edition, notes)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            book_id, row["title"], row["subtitle"], row["authors"], row["series"],
            f"{row['isbn13']} {row['isbn10']}", row["tags"].replace(",", " "),
            row["publisher"], row["edition"], row["notes"],
        ),
    )


# ---------- CRUD ----------

def _with_warning(book: dict, fields: dict) -> dict:
    if fields.get("_isbn_warning"):
        book["isbn_warning"] = fields["_isbn_warning"]
    return book


def create_book(data: dict) -> dict:
    fields = _prepare(data)
    if not fields.get("title"):
        raise ValueError("title is required")
    warning = {"_isbn_warning": fields.pop("_isbn_warning")} if "_isbn_warning" in fields else {}
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    with connect() as conn:
        cur = conn.execute(f"INSERT INTO books ({cols}) VALUES ({marks})", list(fields.values()))
        book_id = cur.lastrowid
        _write_sort_keys(conn, book_id)
        _sync_fts(conn, book_id)
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return _with_warning(row_to_dict(row), warning)


def update_book(book_id: int, data: dict) -> dict | None:
    with connect() as conn:
        existing = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if not existing:
            return None
        fields = _prepare(data, dict(existing))
        warning = {"_isbn_warning": fields.pop("_isbn_warning")} if "_isbn_warning" in fields else {}
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE books SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                [*fields.values(), book_id],
            )
            _write_sort_keys(conn, book_id)
            _sync_fts(conn, book_id)
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return _with_warning(row_to_dict(row), warning)


def get_book(book_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return row_to_dict(row) if row else None


def delete_book(book_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.execute("DELETE FROM books_fts WHERE rowid = ?", (book_id,))
        return row_to_dict(row)


SORTS = {
    "recent": "created_at DESC, id DESC",
    "title": "sort_title, title COLLATE NOCASE",
    "author": "sort_author, sort_title, title COLLATE NOCASE",
    "series": "sort_series, title COLLATE NOCASE",
    "read": "read_at DESC, title COLLATE NOCASE",
}


def _filters(owner: str, tag: str, location: str, missing_isbn: bool, read: str, q: str = "",
             format: str = "", no_cover: bool = False, signed: bool = False, first_printing: bool = False,
             condition: str = "", min_pages: int = 0, max_pages: int = 0) -> tuple[str, list]:  # noqa: A002
    where, args = [], []
    if min_pages:
        where.append("page_count >= ?")
        args.append(min_pages)
    if max_pages:
        where.append("page_count > 0 AND page_count <= ?")
        args.append(max_pages)
    if signed:
        where.append("signed = 1")
    if first_printing:
        where.append("first_printing = 1")
    if condition:
        where.append("condition = ?")
        args.append(condition)
    if q.strip():
        # Every word must appear in the title, subtitle, authors or series (instr, so "_" and "%" are literal).
        for word in _tokens(q):
            where.append("instr(lower(title || ' ' || subtitle || ' ' || authors || ' ' || series), ?) > 0")
            args.append(word)
    if format:
        where.append("format = ?")
        args.append(format)
    if no_cover:
        where.append("cover_file = '' AND cover_url = ''")
    if read == "read":
        where.append("read_at != ''")
    elif read == "unread":
        where.append("read_at = ''")
    if missing_isbn:
        where.append("isbn13 = '' AND isbn10 = ''")
    if owner:
        where.append("owner = ?")
        args.append(owner)
    if location:
        where.append("location = ?")
        args.append(location)
    if tag:
        # instr, not LIKE: "_" and "%" in a tag must not act as wildcards.
        where.append("instr(',' || tags || ',', ?) > 0")
        args.append(f",{tag.lower()},")
    return (" WHERE " + " AND ".join(where)) if where else "", args


def list_books(owner: str = "", tag: str = "", location: str = "", sort: str = "recent",
               limit: int = 500, offset: int = 0, missing_isbn: bool = False,
               read: str = "", q: str = "", format: str = "", no_cover: bool = False,  # noqa: A002
               signed: bool = False, first_printing: bool = False, condition: str = "", min_pages: int = 0,
               max_pages: int = 0) -> list[dict]:
    clause, args = _filters(owner, tag, location, missing_isbn, read, q, format, no_cover, signed, first_printing,
                            condition, min_pages, max_pages)
    sql = f"SELECT * FROM books{clause} ORDER BY {SORTS.get(sort, SORTS['recent'])} LIMIT ? OFFSET ?"
    with connect() as conn:
        return [row_to_dict(r) for r in conn.execute(sql, [*args, limit, offset])]


def count_books(owner: str = "", tag: str = "", location: str = "", missing_isbn: bool = False,
                read: str = "", q: str = "", format: str = "", no_cover: bool = False,  # noqa: A002
                signed: bool = False, first_printing: bool = False, condition: str = "", min_pages: int = 0,
                max_pages: int = 0) -> int:
    """Number of books matching the same filters as list_books (no filters = whole library)."""
    clause, args = _filters(owner, tag, location, missing_isbn, read, q, format, no_cover, signed, first_printing,
                            condition, min_pages, max_pages)
    with connect() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM books{clause}", args).fetchone()[0]


def get_setting(key: str, default: str = "") -> str:
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


def yearly_goal() -> int:
    try:
        return max(0, int(get_setting("yearly_goal", "0")))
    except ValueError:
        return 0


def read_in_year(year: int) -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM books WHERE substr(read_at, 1, 4) = ?", (str(year),)).fetchone()[0]


def _top(counter: dict[str, int], n: int = 10) -> list[dict]:
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    return [{"name": k, "count": v} for k, v in ranked[:n]]


def stats() -> dict:
    """Counts for the stats page. Copies are not multiplied in: this counts titles on the shelf."""
    owners: dict[str, int] = {}
    formats: dict[str, int] = {}
    decades: dict[str, int] = {}
    authors: dict[str, int] = {}
    tags: dict[str, int] = {}
    years: dict[str, dict] = {}
    with connect() as conn:
        rows = conn.execute(
            "SELECT owner, format, published_year, authors, tags, page_count, read_at FROM books").fetchall()
    for r in rows:
        owners[r["owner"] or "Nobody"] = owners.get(r["owner"] or "Nobody", 0) + 1
        if r["format"]:
            formats[r["format"]] = formats.get(r["format"], 0) + 1
        year = (r["published_year"] or "")[:4]
        if year.isdigit():
            dec = f"{year[:3]}0s"
            decades[dec] = decades.get(dec, 0) + 1
        first = _first_author(r["authors"])
        if first:
            authors[first] = authors.get(first, 0) + 1
        for t in (r["tags"] or "").split(","):
            if t:
                tags[t] = tags.get(t, 0) + 1
        if (r["read_at"] or "")[:4].isdigit():
            y = years.setdefault(r["read_at"][:4], {"year": r["read_at"][:4], "books": 0, "pages": 0})
            y["books"] += 1
            y["pages"] += r["page_count"] or 0
    return {
        "total": len(rows), "read": sum(y["books"] for y in years.values()),
        "owners": _top(owners), "formats": _top(formats),
        "decades": [{"name": k, "count": decades[k]} for k in sorted(decades)],
        "authors": _top(authors), "tags": _top(tags),
        "years": sorted(years.values(), key=lambda y: y["year"], reverse=True),
        "goal": yearly_goal(),
    }


def year_review(year: int) -> dict:
    """What happened in one calendar year: books read, added to the library and bought (B36)."""
    y = str(year)
    with connect() as conn:
        read = [row_to_dict(r) for r in conn.execute(
            "SELECT * FROM books WHERE substr(read_at, 1, 4) = ? ORDER BY read_at", (y,))]
        added = conn.execute("SELECT COUNT(*) FROM books WHERE substr(created_at, 1, 4) = ?", (y,)).fetchone()[0]
        bought = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(CAST(NULLIF(price, '') AS REAL)), 0) FROM books"
            " WHERE substr(purchased_at, 1, 4) = ?", (y,)).fetchone()
    authors: dict[str, int] = {}
    months = [0] * 12
    for b in read:
        first = _first_author(b["authors"])
        if first:
            authors[first] = authors.get(first, 0) + 1
        months[int(b["read_at"][5:7]) - 1] += 1
    with_pages = [b for b in read if b["page_count"]]
    busiest = max(range(12), key=lambda i: months[i]) if read else None
    return {
        "year": year, "read": len(read), "added": added, "bought": bought[0], "spent": round(bought[1], 2),
        "pages": sum(b["page_count"] for b in with_pages),
        "longest": max(with_pages, key=lambda b: b["page_count"]) if with_pages else None,
        "top_authors": _top(authors, 5), "per_month": months,
        "busiest_month": busiest + 1 if busiest is not None and months[busiest] else None,
        "books": read,
    }


WISH_FIELDS = ("title", "authors", "isbn13", "isbn10", "format", "wanted_by", "notes", "cover_url")


def list_wishes() -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM wishes ORDER BY id DESC")]


def add_wish(data: dict) -> dict:
    fields = {k: (data.get(k) or "").strip() for k in WISH_FIELDS}
    if not fields["title"]:
        raise ValueError("title is required")
    fields["isbn13"], fields["isbn10"] = normalize_isbns(fields["isbn13"], fields["isbn10"])
    with connect() as conn:
        cur = conn.execute(f"INSERT INTO wishes ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                           list(fields.values()))
        return dict(conn.execute("SELECT * FROM wishes WHERE id = ?", (cur.lastrowid,)).fetchone())


def delete_wish(wish_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM wishes WHERE id = ?", (wish_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM wishes WHERE id = ?", (wish_id,))
        return dict(row) if row else None


def buy_wish(wish_id: int, owner: str = "") -> dict | None:
    """Move a wish into the library in one step, keeping what we know about it."""
    wish = delete_wish(wish_id)
    if not wish:
        return None
    data = {k: wish[k] for k in ("title", "authors", "isbn13", "isbn10", "format", "notes", "cover_url") if wish[k]}
    data["owner"] = owner or wish["wanted_by"]
    try:
        return create_book(data)
    except Exception:
        add_wish(wish)   # never lose the wish if the book could not be created
        raise


def find_wishes(text: str = "", authors: str = "", isbn13: str = "", isbn10: str = "") -> list[dict]:
    """Wishes that are this book: same ISBN, or the same main title (and author surname when both are known)."""
    i13, i10 = normalize_isbns(isbn13, isbn10)
    query = _query_forms(text) if text else None
    surname = (_tokens(_first_author(authors)) or [""])[-1] if authors else ""
    out = []
    for w in list_wishes():
        if (i13 and w["isbn13"] == i13) or (i10 and w["isbn10"] == i10):
            out.append(w)
        elif query and query[0] and _owns_title(query, _title_forms({**w, "subtitle": ""})):
            if surname and w["authors"] and surname not in _tokens(w["authors"]):
                continue
            out.append(w)
    return out


def wishlist_text() -> str:
    """The wishlist as a plain bulleted list, ready to paste into a text message."""
    lines = []
    for w in reversed(list_wishes()):
        line = f"- {w['title']}"
        if w["authors"]:
            line += f" by {w['authors']}"
        if w["format"]:
            line += f" ({w['format'].lower()})"
        lines.append(line)
    return "\n".join(lines)


LOAN_WEEKS = int(os.environ.get("BOOKSHELF_LOAN_WEEKS", "4"))   # a loan older than this is flagged overdue


def _loan_row(r: sqlite3.Row) -> dict:
    from datetime import date

    d = dict(r)
    try:
        d["days_out"] = (date.today() - date.fromisoformat(d["lent_at"])).days
    except ValueError:
        d["days_out"] = 0
    d["overdue"] = not d["returned_at"] and d["days_out"] > LOAN_WEEKS * 7
    return d


def open_loan(book_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM loans WHERE book_id = ? AND returned_at = '' ORDER BY id DESC LIMIT 1",
                         (book_id,)).fetchone()
    return _loan_row(r) if r else None


def lend_book(book_id: int, borrower: str, lent_at: str = "", note: str = "") -> dict:
    from datetime import date

    borrower = (borrower or "").strip()
    if not borrower:
        raise ValueError("Who borrowed it?")
    if open_loan(book_id):
        raise ValueError("This book is already lent out")
    with connect() as conn:
        cur = conn.execute("INSERT INTO loans (book_id, borrower, lent_at, note) VALUES (?, ?, ?, ?)",
                           (book_id, borrower, lent_at or date.today().isoformat(), note.strip()))
        return _loan_row(conn.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone())


def return_loan(loan_id: int, returned_at: str = "") -> dict | None:
    from datetime import date

    with connect() as conn:
        r = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        if not r:
            return None
        if not r["returned_at"]:
            conn.execute("UPDATE loans SET returned_at = ? WHERE id = ?",
                         (returned_at or date.today().isoformat(), loan_id))
        return _loan_row(conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone())


def lent_out() -> list[dict]:
    """Every book that is out right now, longest-out first, with the book's title for the home screen."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT l.*, b.title, b.authors, b.cover_file, b.cover_url FROM loans l JOIN books b ON b.id = l.book_id"
            " WHERE l.returned_at = '' ORDER BY l.lent_at, l.id").fetchall()
    out = []
    for r in rows:
        d = _loan_row(r)
        d["cover"] = f"/covers/{d['cover_file']}" if d.get("cover_file") else (d.get("cover_url") or "")
        out.append(d)
    return out


def borrowers() -> list[str]:
    with connect() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT borrower FROM loans ORDER BY borrower COLLATE NOCASE")]


def random_unread(owner: str = "", tag: str = "", format: str = "", min_pages: int = 0,  # noqa: A002
                  max_pages: int = 0) -> dict | None:
    """One unread book, picked at random, from those that match (B33)."""
    clause, args = _filters(owner, tag, "", False, "unread", "", format, False, False, False, "", min_pages, max_pages)
    with connect() as conn:
        row = conn.execute(f"SELECT * FROM books{clause} ORDER BY RANDOM() LIMIT 1", args).fetchone()
    return row_to_dict(row) if row else None


def _series_key(name: str) -> str:
    return " ".join(_tokens(name))


def _number(text: str) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", text or "")
    return float(m.group()) if m else None


def _ranges(numbers: list[int]) -> str:
    """[1, 2, 3, 5] -> "#1–#3, #5"."""
    out, run = [], []
    for n in sorted(set(numbers)):
        if run and n == run[-1] + 1:
            run.append(n)
            continue
        if run:
            out.append(run)
        run = [n]
    if run:
        out.append(run)
    return ", ".join(f"#{r[0]}" if len(r) == 1 else f"#{r[0]}–#{r[-1]}" for r in out)


def series_summary(name: str) -> dict | None:
    """Everything owned in one series, ordered, with "You own 3 of 7" and the missing numbers."""
    key = _series_key(name)
    if not key:
        return None
    with connect() as conn:
        rows = [r for r in conn.execute("SELECT * FROM books WHERE series != '' ORDER BY sort_series, id")
                if _series_key(r["series"]) == key]
        total_row = conn.execute("SELECT total FROM series_info WHERE key = ?", (key,)).fetchone()
    if not rows:
        return None
    books = [row_to_dict(r) for r in rows]
    owned = sorted({int(n) for b in books if (n := _number(b["series_number"])) is not None and n == int(n)})
    total = total_row["total"] if total_row else 0
    return {
        "name": books[0]["series"], "books": books, "owned_numbers": owned, "owned_text": _ranges(owned),
        "total": total, "owned_count": len({b["id"] for b in books}),
        "missing": [n for n in range(1, total + 1) if n not in owned] if total else [],
    }


def set_series_total(name: str, total: int) -> None:
    key = _series_key(name)
    with connect() as conn:
        if total > 0:
            conn.execute("INSERT OR REPLACE INTO series_info (key, total) VALUES (?, ?)", (key, total))
        else:
            conn.execute("DELETE FROM series_info WHERE key = ?", (key,))


def add_release(ol_key: str, title: str, author: str, year: str = "", cover_url: str = "") -> bool:
    """Store a suggestion. False when this work was already suggested (whatever became of it)."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO releases (ol_key, title, author, year, cover_url) VALUES (?, ?, ?, ?, ?)",
            (ol_key, title, author, year, cover_url))
        return cur.rowcount > 0


def release_known(title: str, author: str) -> bool:
    """True when a suggestion with this title and author exists already, under any status."""
    wanted = " ".join(_tokens(title))
    with connect() as conn:
        return any(" ".join(_tokens(r["title"])) == wanted
                   for r in conn.execute("SELECT title FROM releases WHERE author = ?", (author,)))


def list_releases() -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM releases WHERE status = 'new' ORDER BY year DESC, id DESC")]


def set_release_status(release_id: int, status: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE releases SET status = ? WHERE id = ?", (status, release_id))
        return {**dict(row), "status": status}


def count_missing_isbn() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM books WHERE isbn13 = '' AND isbn10 = ''").fetchone()[0]


ARTICLES = {"the", "a", "an"}
# FTS columns that describe the book itself; notes, publisher and edition text are "also mentioned".
CORE_COLUMNS = "title subtitle authors series isbn tags"
FUZZY_CUTOFF = 0.72   # only used to suggest "Did you mean…?", never to say "You own this"


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", _fold(text).lower())


def _drop_article(tokens: list[str]) -> list[str]:
    return tokens[1:] if len(tokens) > 1 and tokens[0] in ARTICLES else tokens


def _within_one(a: str, b: str) -> bool:
    """True when a and b differ by one typo: a substitution, insertion, deletion or swapped pair."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = sorted((a, b), key=len)
    i = 0
    while i < len(short) and short[i] == long_[i]:
        i += 1
    return short[i:] == long_[i + 1:]


def _same_title(wanted: list[str], have: list[str]) -> bool:
    """Same title word for word, allowing at most one typo, and only inside longer words."""
    if not wanted or len(wanted) != len(have):
        return False
    typos = 0
    for w, h in zip(wanted, have, strict=True):
        if w == h:
            continue
        if len(w) >= 5 and len(h) >= 5 and _within_one(w, h):
            typos += 1
            continue
        return False
    return typos <= 1


def _title_forms(row) -> tuple[set[str], list[list[str]]]:
    """A book's author words and the token lists its title can be known by (computed once per database state)."""
    return set(_tokens(row["authors"])), [
        _drop_article(_tokens(_main_title(row["title"]))),
        _drop_article(_tokens(row["title"])),
        _drop_article(_tokens(f"{row['title']} {row['subtitle']}")),
    ]


def _owns_title(query: tuple[list[str], list[list[str]]], forms: tuple[set[str], list[list[str]]]) -> bool:
    """Is this book the one the query names? Compares main titles (subtitle and edition suffix removed).

    `query` is (tokens, base variants), prepared once per search by _query_forms."""
    author_words, haves = forms
    q_tokens, variants = query[0], list(query[1])
    if author_words:
        rest = [t for t in q_tokens if t not in author_words]
        if rest and len(rest) < len(q_tokens):
            variants.append(_drop_article(rest))
    return any(_same_title(v, h) for v in variants for h in haves)


def _query_forms(q: str) -> tuple[list[str], list[list[str]]]:
    tokens = _tokens(q)
    return tokens, [_drop_article(_tokens(_main_title(q))), _drop_article(tokens)]


def _title_index() -> list[tuple[int, tuple[set[str], list[list[str]]]]]:
    def build():
        with connect() as conn:
            return [(r["id"], _title_forms(r)) for r in conn.execute(
                "SELECT id, title, subtitle, authors FROM books ORDER BY id")]
    return _memoized("titles", build)


def _by_ids(conn: sqlite3.Connection, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    found = {r["id"]: r for r in conn.execute(f"SELECT * FROM books WHERE id IN ({marks})", ids)}
    return [row_to_dict(found[i]) for i in ids if i in found]


def search(q: str, limit: int = 25) -> dict:
    """Answer "do we own this?". Verdict order: ISBN match, then main-title match (strict), else suggestions.

    Returns {"verdict": "owned" | "similar" | "mentioned" | "none", "owned", "similar", "mentioned", "total"}.
    "similar" is the amber "Did you mean…?" list (partial titles, authors, typos); "mentioned" holds hits that
    only appear in notes, publisher or edition text. Each list is capped at `limit`; `total` is the real count.
    """
    out: dict = {"verdict": "none", "owned": [], "similar": [], "mentioned": [], "total": 0, "wishes": []}
    q = (q or "").strip()
    if not q:
        return out
    # Load the in-memory indexes before opening a connection: an open connection touches the -wal file,
    # which would make the cache think the database had changed.
    titles, catalog = _title_index(), _catalog()
    with connect() as conn:
        owned_ids: list[int] = []
        isbn_query = len(clean_isbn(q)) in (10, 13) and re.fullmatch(r"[0-9Xx\-\s]+", q) is not None
        if isbn_query:
            i13, i10 = normalize_isbns(clean_isbn(q), None)
            owned_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM books WHERE (isbn13 != '' AND isbn13 = ?) OR (isbn10 != '' AND isbn10 = ?)"
                " ORDER BY id", (i13, i10))]
        if not owned_ids:
            qf = _query_forms(q)
            owned_ids = [i for i, forms in titles if _owns_title(qf, forms)]
        owned_set = set(owned_ids)

        similar_ids: list[int] = []
        mentioned_ids: list[int] = []
        tokens = _tokens(q)
        if tokens:
            match = " ".join(f'"{t}"*' for t in tokens)
            order = f" ORDER BY bm25(books_fts, {FTS_WEIGHTS})"
            base = "SELECT f.rowid FROM books_fts f WHERE books_fts MATCH ?"
            core = [r[0] for r in conn.execute(base + order, (f"{{{CORE_COLUMNS}}} : ({match})",))]
            everywhere = [r[0] for r in conn.execute(base + order, (match,))]
            similar_ids = [i for i in core if i not in owned_set]
            core_set = set(core)
            mentioned_ids = [i for i in everywhere if i not in core_set and i not in owned_set]
        if not similar_ids and not mentioned_ids and not isbn_query:
            similar_ids = [r["id"] for r in _fuzzy(conn, q, 1000, catalog) if r["id"] not in owned_set]

        out["owned"] = _by_ids(conn, owned_ids[:limit])
        out["similar"] = _by_ids(conn, similar_ids[:limit])
        out["mentioned"] = _by_ids(conn, mentioned_ids[:limit])
        out["total"] = len(owned_ids) + len(similar_ids) + len(mentioned_ids)
    out["wishes"] = find_wishes(q, isbn13=q if isbn_query else "")
    out["verdict"] = ("owned" if out["owned"] else "similar" if out["similar"]
                      else "mentioned" if out["mentioned"] else "none")
    return out


def _stamp() -> tuple:
    """Changes whenever the database file does, whichever process wrote it (this app, the importer, a restore)."""
    parts: list = [str(DB_PATH)]
    for suffix in ("", "-wal"):
        try:
            st = os.stat(f"{DB_PATH}{suffix}")
            parts += [st.st_mtime_ns, st.st_size]
        except OSError:
            parts += [0, 0]
    return tuple(parts)


_memo: dict[str, tuple[tuple, object]] = {}


def _memoized(key: str, build):
    """Compute build() once per database state; any write (by anyone) invalidates it. B16."""
    stamp = _stamp()
    hit = _memo.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    value = build()
    _memo[key] = (stamp, value)
    return value


def _catalog() -> list[tuple]:
    """(id, lowercased searchable texts with their words) for every book, kept in memory between writes."""
    def build():
        out = []
        with connect() as conn:
            for r in conn.execute("SELECT id, title, subtitle, authors, series FROM books"):
                texts = []
                for text in (r["title"], f"{r['title']} {r['subtitle']}", r["authors"], r["series"]):
                    text = (text or "").lower()
                    if text:
                        texts.append((text, text.split()))
                out.append((r["id"], texts))
        return out
    return _memoized("catalog", build)


def _fuzzy(conn: sqlite3.Connection, q: str, limit: int, catalog: list[tuple]) -> list[sqlite3.Row]:
    """Typo-tolerant suggestions ("harry poter"). Suggestions only; see FUZZY_CUTOFF."""
    q = q.lower()
    n = max(1, len(q.split()))
    sm = difflib.SequenceMatcher(None)
    sm.set_seq2(q)   # difflib indexes seq2 once; the many texts are the varying seq1

    def ratio(text: str) -> float:
        sm.set_seq1(text)
        # Cheap upper bounds first: most non-matches are rejected without the real (slow) comparison.
        if sm.real_quick_ratio() < FUZZY_CUTOFF or sm.quick_ratio() < FUZZY_CUTOFF:
            return 0.0
        return sm.ratio()

    scored = []
    for book_id, texts in catalog:
        best = 0.0
        for text, words in texts:
            best = max(best, ratio(text))
            # Compare against same-length windows of words so short queries can match long titles.
            for i in range(max(1, len(words) - n + 1)):
                best = max(best, ratio(" ".join(words[i:i + n])))
        if best >= FUZZY_CUTOFF:
            scored.append((best, book_id))
    scored.sort(key=lambda x: x[0], reverse=True)
    ids = [i for _, i in scored[:limit]]
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM books WHERE id IN ({','.join('?' for _ in ids)})", ids)} if ids else {}
    return [rows[i] for i in ids if i in rows]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def _main_title(title: str) -> str:
    """Title without a subtitle or edition suffix: 'Dune: Deluxe Edition' -> 'Dune'."""
    main = re.split(r"\s*[:(\[–—]|\s+-\s+", title or "", maxsplit=1)[0]
    return main if _words(main) else (title or "")


def find_existing(title: str, authors: str = "", isbn13: str = "", isbn10: str = "") -> list[dict]:
    """Books already in the library that look like this one (for duplicate warnings)."""
    i13, i10 = normalize_isbns(isbn13, isbn10)
    with connect() as conn:
        if i13 or i10:
            rows = conn.execute(
                "SELECT * FROM books WHERE (isbn13 != '' AND isbn13 = ?) OR (isbn10 != '' AND isbn10 = ?)",
                (i13, i10),
            ).fetchall()
            if rows:
                return [row_to_dict(r) for r in rows]
        # Match on the main title, so "Dune: Deluxe Edition" still finds "Dune".
        title_tokens = _words(_main_title(title))
        if not title_tokens:
            return []
        match = "title : (" + " ".join(f'"{t}"' for t in title_tokens) + ")"
        rows = conn.execute(
            "SELECT b.* FROM books_fts f JOIN books b ON b.id = f.rowid WHERE books_fts MATCH ? LIMIT 10",
            (match,),
        ).fetchall()
    # Require the title to match closely, and the author's surname if we know it.
    wanted_full = " ".join(_words(title))
    wanted_main = " ".join(title_tokens)
    surname = (re.findall(r"\w+", authors.lower()) or [""])[-1] if authors else ""
    out = []
    for r in rows:
        have_full = " ".join(_words(r["title"]))
        have_main = " ".join(_words(_main_title(r["title"])))
        same_main = wanted_main == have_main
        if not same_main and difflib.SequenceMatcher(None, wanted_full, have_full).ratio() < 0.8:
            continue
        if surname and r["authors"] and surname not in r["authors"].lower():
            continue
        out.append(row_to_dict(r))
    return out


def duplicates(title: str, authors: str = "", isbn13: str = "", isbn10: str = "") -> dict:
    """Edition-aware duplicate check (owner rule 5): same ISBN is the same edition, a different ISBN is a
    different edition the household also owns. Without an ISBN we can't tell, so every look-alike counts.

    Returns {"duplicates": [...], "other_editions": [...]}.
    """
    found = find_existing(title, authors, isbn13, isbn10)
    i13, i10 = normalize_isbns(isbn13, isbn10)
    if not (i13 or i10):
        return {"duplicates": found, "other_editions": []}
    same = [d for d in found if (i13 and d["isbn13"] == i13) or (i10 and d["isbn10"] == i10)]
    return {"duplicates": same, "other_editions": [d for d in found if d not in same]}


def cache_get(isbn: str, max_age: float) -> str | None:
    """Cached lookup JSON for an ISBN, or None when absent or older than max_age seconds."""
    import time
    with connect() as conn:
        row = conn.execute("SELECT body, fetched_at FROM lookup_cache WHERE isbn = ?", (isbn,)).fetchone()
    return row["body"] if row and time.time() - row["fetched_at"] < max_age else None


def cache_put(isbn: str, body: str) -> None:
    import time
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO lookup_cache (isbn, body, fetched_at) VALUES (?, ?, ?)",
                     (isbn, body, time.time()))


def match_for_scan(title: str, authors: str, isbn13: str, isbn10: str) -> dict:
    """Sort what's in the library into: same ISBN, imported copies lacking an ISBN, and other editions."""
    i13, i10 = normalize_isbns(isbn13, isbn10)
    exact = []
    if i13 or i10:
        with connect() as conn:
            exact = [row_to_dict(r) for r in conn.execute(
                "SELECT * FROM books WHERE (isbn13 != '' AND isbn13 = ?) OR (isbn10 != '' AND isbn10 = ?)",
                (i13, i10))]
    seen = {b["id"] for b in exact}
    candidates, others = [], []
    if title:
        for b in find_existing(title, authors):
            if b["id"] in seen:
                continue
            (candidates if not b["isbn13"] and not b["isbn10"] else others).append(b)
    return {"exact": exact, "candidates": candidates, "other_editions": others}


def snapshot() -> list[dict]:
    """A compact copy of the library for offline search in the browser (B12). No location (owner rule 6)."""
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, title, subtitle, authors, isbn13, isbn10, owner, read_at FROM books ORDER BY id")]


def facets() -> dict:
    def build():
        with connect() as conn:
            owners = [r[0] for r in conn.execute("SELECT DISTINCT owner FROM books WHERE owner != '' ORDER BY owner")]
            locations = [r[0] for r in conn.execute(
                "SELECT DISTINCT location FROM books WHERE location != '' ORDER BY location")]
            tag_counts: dict[str, int] = {}
            for (tags,) in conn.execute("SELECT tags FROM books WHERE tags != ''"):
                for t in tags.split(","):
                    tag_counts[t] = tag_counts.get(t, 0) + 1
        tags = sorted(tag_counts, key=lambda t: (-tag_counts[t], t))
        return {"owners": owners, "locations": locations, "tags": tags}
    return {k: list(v) for k, v in _memoized("facets", build).items()}


def summary() -> dict:
    """Everything /api/config needs from the library, recomputed only after a write."""
    return _memoized("summary", lambda: {**facets(), "count": count_books(), "missing_isbn": count_missing_isbn()})


def rebuild_fts() -> int:
    """Rebuild the search index from the books table. Returns the number of books indexed."""
    with connect() as conn:
        conn.execute("DELETE FROM books_fts")
        ids = [r[0] for r in conn.execute("SELECT id FROM books")]
        for book_id in ids:
            _sync_fts(conn, book_id)
    return len(ids)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m app.db", description="Database maintenance")
    ap.add_argument("--rebuild-index", action="store_true", help="rebuild the search index from the books")
    args = ap.parse_args(argv)
    if args.rebuild_index:
        init()
        print(f"Search index rebuilt for {rebuild_fts()} books")
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
