"""SQLite storage with an FTS5 index for fast, typo-tolerant title/author search."""

from __future__ import annotations

import difflib
import os
import re
import sqlite3
import tempfile
import unicodedata
from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(os.environ.get("BOOKSHELF_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
COVERS_DIR = DATA_DIR / "covers"
DB_PATH = DATA_DIR / "bookshelf.db"

# Columns the API reads/writes (besides id and timestamps).
FIELDS = [
    "title", "subtitle", "authors", "isbn13", "isbn10", "publisher", "published_year",
    "series", "series_number", "edition", "format", "page_count", "description",
    "owner", "location", "tags", "notes", "cover_url", "cover_file", "copies", "read_at",
]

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
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_books_isbn13 ON books(isbn13);
CREATE INDEX IF NOT EXISTS idx_books_isbn10 ON books(isbn10);

-- Numbers of deleted books. SQLite would give the highest one out again, and a page still open on another phone would
-- then change or delete the wrong book.
CREATE TABLE IF NOT EXISTS deleted_ids (id INTEGER PRIMARY KEY);

-- Standalone FTS index keyed by book id; kept in sync from Python.
CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
    title, subtitle, authors, series, isbn, tags, publisher, edition, notes,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

# bm25 weights, same order as the FTS columns above.
FTS_WEIGHTS = "10.0, 3.0, 6.0, 4.0, 10.0, 2.0, 1.0, 1.0, 1.0"
# Notes aren't in here: they mention books you don't have.
SEARCH_COLUMNS = "title subtitle authors series isbn tags publisher edition"


def init() -> None:
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Lightweight migration for databases created before a column existed.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)")}
        if "read_at" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN read_at TEXT NOT NULL DEFAULT ''")


_scratch: ContextVar[Path | None] = ContextVar("scratch_db", default=None)


@contextmanager
def scratch_copy():
    """Within this block, and only for the current task, reads and writes go to a copy that is thrown away."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "scratch.db"
        with connect() as src, closing(sqlite3.connect(path)) as dst:
            src.backup(dst)
        token = _scratch.set(path)
        try:
            yield
        finally:
            _scratch.reset(token)


@contextmanager
def connect():
    conn = sqlite3.connect(_scratch.get() or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------- ISBN helpers ----------

# The ISBN-13 decides which edition a record is. The ISBN-10 only counts without one: records autofilled from
# Open Library can carry the ISBN-10 of a different edition. Takes (isbn13, isbn10).
SAME_ISBN = "(isbn13 != '' AND isbn13 = ?) OR (isbn13 = '' AND isbn10 != '' AND isbn10 = ?)"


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


# ---------- row <-> dict ----------

def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = [t for t in (d.get("tags") or "").split(",") if t]
    d["cover"] = f"/covers/{d['cover_file']}" if d.get("cover_file") else (d.get("cover_url") or "")
    return d


def _prepare(data: dict) -> dict:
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
        out["isbn13"], out["isbn10"] = normalize_isbns(out.get("isbn13"), out.get("isbn10"))
    for k, v in list(out.items()):
        if v is None and k not in ("page_count",):
            out[k] = ""
        elif isinstance(v, str):
            out[k] = v.strip()
    return out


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

def create_book(data: dict) -> dict:
    fields = _prepare(data)
    if not fields.get("title"):
        raise ValueError("title is required")
    if data.get("created_at"):  # from an exported file: keep the day it was really added
        fields["created_at"] = data["created_at"]
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    with connect() as conn:
        cur = conn.execute(
            f"INSERT INTO books (id, {cols}) VALUES ((SELECT COALESCE(MAX(id), 0) + 1 FROM"
            f" (SELECT id FROM books UNION ALL SELECT id FROM deleted_ids)), {marks})", list(fields.values()))
        book_id = cur.lastrowid
        _sync_fts(conn, book_id)
        return row_to_dict(conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone())


def update_book(book_id: int, data: dict) -> dict | None:
    fields = _prepare(data)
    with connect() as conn:
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE books SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                [*fields.values(), book_id],
            )
            _sync_fts(conn, book_id)
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return row_to_dict(row) if row else None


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
        conn.execute("INSERT OR IGNORE INTO deleted_ids (id) VALUES (?)", (book_id,))
        return row_to_dict(row)


SORTS = {
    "recent": "created_at DESC, id DESC",
    "title": "title COLLATE NOCASE, id",
    "author": "authors COLLATE NOCASE, title COLLATE NOCASE, id",
    "read": "read_at DESC, title COLLATE NOCASE, id",
}


def list_books(owner: str = "", tag: str = "", location: str = "", sort: str = "recent",
               limit: int = 500, offset: int = 0, missing_isbn: bool = False,
               read: str = "") -> list[dict]:
    where, args = [], []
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
        where.append("instr(',' || tags || ',', ?) > 0")
        args.append(f",{tag.strip().lower()},")
    sql = "SELECT * FROM books"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {SORTS.get(sort, SORTS['recent'])} LIMIT ? OFFSET ?"
    with connect() as conn:
        return [row_to_dict(r) for r in conn.execute(sql, [*args, limit, offset])]


def count_books() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]


def count_missing_isbn() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM books WHERE isbn13 = '' AND isbn10 = ''").fetchone()[0]


NUMBER_WORDS = {w: str(n) for words in (
    "one two three four five six seven eight nine ten eleven twelve",
    "i ii iii iv v vi vii viii ix x xi xii",
) for n, w in enumerate(words.split(), 1)}


def _numbers(text: str) -> set[str]:
    """Every number in a text, however it's written: 'Vol. 03', 'volume three' and 'III' all give '3'."""
    out = set()
    for t in re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", (text or "").lower()):
        if t[0].isdigit():
            whole, _, part = t.partition(".")
            out.add((whole.lstrip("0") or "0") + (f".{part}" if part.strip("0") else ""))
        elif t in NUMBER_WORDS:
            out.add(NUMBER_WORDS[t])
    return out


ROMAN = set("i ii iii iv v vi vii viii ix x xi xii".split())


def _fts_query(tokens: list[str]) -> str:
    # Words match by prefix while you type, but volume 1 isn't volume 10 and World War I isn't World War II.
    return " ".join(f'"{t}"' if t.isdigit() and len(t) <= 2 or t in ROMAN and len(tokens) > 1 else f'"{t}"*'
                    for t in tokens)


def search(q: str, limit: int = 25) -> list[dict]:
    """Books that answer "do we own this?": by ISBN, by the words of the title or author, or else by words that look
    like them. "close" tells the last kind apart: it's a guess at a typo, not a yes."""
    q = (q or "").strip()
    if not q:
        return []
    with connect() as conn:
        # Exact ISBN (with or without hyphens, 10 or 13 digits).
        digits = clean_isbn(q)
        if len(digits) in (10, 13) and re.fullmatch(r"[0-9Xx\-\s]+", q):
            i13, i10 = normalize_isbns(digits, None)
            rows = conn.execute(f"SELECT * FROM books WHERE {SAME_ISBN}", (i13, i10)).fetchall()
            # A complete ISBN is one exact edition: don't fall through to a near match.
            if rows or valid_isbn(digits):
                return [{**row_to_dict(r), "close": False} for r in rows]

        tokens = re.findall(r"\w+", _fold(q))
        if not tokens:
            return []
        rows = conn.execute(
            f"SELECT b.* FROM books_fts f JOIN books b ON b.id = f.rowid"
            f" WHERE books_fts MATCH ? ORDER BY bm25(books_fts, {FTS_WEIGHTS})",
            (f"{{{SEARCH_COLUMNS}}} : ({_fts_query(tokens)})",),
        ).fetchall()
        found = [(r, False) for r in rows if _is_about(tokens, r)] or _fuzzy(conn, q)
        return [{**row_to_dict(r), "close": close} for r, close in found[:limit]]


def _is_about(typed: list[str], row: sqlite3.Row) -> bool:
    """Whether the words found are in the title, or are the author's name. Someone looking for "The Gift" doesn't own it
    because The Hobbit has the tag "gift", nor "The King" because Stephen King wrote The Shining."""
    words = [w for w in typed if w not in FILLERS and (len(w) > 1 or len(typed) == 1)] or typed
    title = re.findall(r"\w+", _fold(" ".join((row["title"], row["subtitle"], row["series"], row["isbn13"], row["isbn10"]))))
    if any(t.startswith(w) for w in words for t in title):
        return True
    authors = re.findall(r"\w+", _fold(row["authors"]))
    return typed[0] not in ARTICLES and all(any(a.startswith(w) for a in authors) for w in words)


def search_elsewhere(q: str, limit: int = 25) -> list[dict]:
    """Books that have every word somewhere, in tags, notes, publisher or edition as well. Doesn't say anything about
    owning a book called that."""
    tokens = re.findall(r"\w+", _fold(q or ""))
    if not tokens:
        return []
    with connect() as conn:
        rows = conn.execute(
            "SELECT b.* FROM books_fts f JOIN books b ON b.id = f.rowid"
            " WHERE books_fts MATCH ? ORDER BY bm25(books_fts) LIMIT ?", (_fts_query(tokens), limit),
        ).fetchall()
        return [row_to_dict(r) for r in rows]


# Small words people leave out, add or mix up.
FILLERS = set("the a an of and in on at to for from with by teh hte".split())


def _word_score(typed: str, word: str, alone: bool) -> float:
    """1 for the same word, a bit less for its beginning or a typo, 0 for another word."""
    if typed == word:
        return 1.0
    if min(len(typed), len(word)) < 3:
        return 0.0
    if word.startswith(typed):
        return 0.95
    same_start = typed[0] == word[0]
    if same_start and sorted(typed) == sorted(word):
        return 0.9
    if len(typed) < 4 or not same_start and min(len(typed), len(word)) < 5:
        return 0.0  # short words are too much alike: god, good; one, gone
    score = difflib.SequenceMatcher(None, typed, word).ratio()
    # One wrong letter in a word of four is 0.75. That also turns "last" into "lost", so only when it's all there is.
    return score if score > 0.8 or alone and same_start and score >= 0.75 else 0.0


def _joined(text: str) -> set[str]:
    """The words of a text, and up to three of them written as one: "leguin", "goodomens"."""
    parts = re.findall(r"\w+", _fold(text))
    return {"".join(parts[i:i + n]) for n in (1, 2, 3) for i in range(len(parts) - n + 1)}


def _fuzzy(conn: sqlite3.Connection, q: str) -> list[tuple[sqlite3.Row, bool]]:
    """For typos: every word typed has to look like a word of the book. Another word or number is another book.
    Returns the books, best first, each with whether something had to be guessed."""
    numbers = _numbers(q)
    typed = re.sub(r"\b(?:volume|vol|book|bk|number|no|part)\b[.\s#]*(?=(\w+))",
                   lambda m: "" if _numbers(m[1]) else m[0], _fold(q))
    asks_for_title = typed.split()[:1] and typed.split()[0] in ARTICLES
    typed = [w for w in re.findall(r"\w+", typed) if w not in FILLERS and not _numbers(w)]
    if not typed:
        return []
    scores: dict[tuple[str, str], float] = {}

    def best(word: str, words: set[str]) -> float:
        for w in words:
            if (word, w) not in scores:
                scores[word, w] = _word_score(word, w, len(typed) == 1)
        return max((scores[word, w] for w in words), default=0.0)

    def match(i: int, single: set[str], joined: set[str]) -> list[float]:
        """A score for each word from i on, [] if one of them isn't in the book."""
        if score := best(typed[i], joined):
            if i + 1 == len(typed):
                return [score]
            if rest := match(i + 1, single, joined):
                return [score, *rest]
        # One word of the book typed as two: "earth sea".
        if i + 1 < len(typed) and (score := best(typed[i] + typed[i + 1], single)) >= 0.95:
            if i + 2 == len(typed):
                return [score, score]
            if rest := match(i + 2, single, joined):
                return [score, score, *rest]
        return []

    found = []
    for row in conn.execute("SELECT * FROM books"):
        title = " ".join((row["title"], row["subtitle"], row["series"]))
        text = f"{title} {row['authors']}"
        if not numbers <= _numbers(f"{text} {row['series_number']}"):
            continue
        result = match(0, set(re.findall(r"\w+", _fold(text))), _joined(text))
        if not result:
            continue
        # As in _is_about: about the title, or about nothing but the author.
        in_title, in_authors = _joined(title), _joined(row["authors"])
        if not any(best(w, in_title) for w in typed) and (asks_for_title or not all(best(w, in_authors) for w in typed)):
            continue
        found.append((sum(result), min(result) < 0.95, row))
    found.sort(key=lambda x: (x[1], -x[0]))
    if found and not found[0][1]:
        found = [f for f in found if not f[1]]  # with real matches there, no guesses
    return [(row, close) for _, close, row in found]


# How sure it is that two titles mean the same book.
OTHER, MAYBE, EDITION, SAME = range(4)

ARTICLES = {"the", "a", "an"}
# A part of a title made of these words tells the edition, not the book: "Dune: Deluxe Edition".
EDITION_WORDS = set(
    "edition editions ed deluxe special anniversary annotated illustrated limited collector collectors revised expanded"
    " updated complete uncut unabridged abridged signed exclusive hardcover hardback paperback movie film tie novel"
    " classic classics international".split())
EDITION_FILLERS = set("s of and in with new tv year years".split())
VOLUME_WORDS = {"volume", "vol", "book", "bk", "number", "no", "part"}
# "(Millennium #1)" at the end of a title, the way Goodreads and Open Library name the series.
SERIES_SUFFIX = re.compile(r"(.*\w.*?)\s*\(([^()]*?)[,;:]?\s*#\s*(\d+(?:\.\d+)?)\)\s*")
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "phd", "md"}
NAME_PARTICLES = {"le", "la", "de", "du", "di", "da", "van", "von", "der", "den", "mac", "mc", "o", "st", "al", "el"}


def _fold(text: str) -> str:
    """Lower case without accents: 'García' and 'Garcia' are the same name."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))
    return plain.casefold().replace("&", " and ")


@lru_cache(maxsize=20_000)
def _title_key(title: str) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...], frozenset[str], frozenset[str]]:
    """All words of a title, its parts without the ones about the edition, the numbers in those parts, and the number
    from a series suffix."""
    text, series_number = _fold(title), frozenset()
    if m := SERIES_SUFFIX.fullmatch(text):
        series = set(re.findall(r"\w+", m[2])) - VOLUME_WORDS - ARTICLES
        if series and series != set(re.findall(r"\w+", m[1])) - ARTICLES:  # in "Saga (Saga, #2)" it's all there is
            text, series_number = m[1], frozenset(_numbers(m[3]))
    parts = []
    for part in re.split(r"[:;,()\[\]–—]|\s-\s", text):
        part = re.sub(r"\b(?:volume|vol|book|bk|number|no|part)\b[.\s#]*(?=\d)", "", part)
        if words := tuple(w for w in re.findall(r"\w+", part) if w not in ARTICLES):
            parts.append(words)
    parts = parts or [(text.strip(),)]
    book = [p for p in parts if not (EDITION_WORDS & set(p) and all(
        w in EDITION_WORDS | EDITION_FILLERS or re.fullmatch(r"\d+(?:st|nd|rd|th)?", w) for w in p))] or parts
    return (tuple(w for p in parts for w in p), tuple(book),
            frozenset(_numbers(" ".join(w for p in book for w in p))), series_number)


@lru_cache(maxsize=20_000)
def _surnames(authors: str) -> frozenset[str]:
    """Every author's last name, for 'Neil Gaiman, Terry Pratchett' as well as for 'Gaiman, Neil'."""
    names = set()
    for name in re.split(r"[,;/]|\band\b", _fold(authors)):
        words = [w for w in re.findall(r"\w+", name) if w not in NAME_SUFFIXES]
        if words and len(words[-1]) > 1:
            names.add(words[-1])
            if len(words) > 1 and words[-2] in NAME_PARTICLES:
                names.add(words[-2] + words[-1])  # Le Guin, LeGuin
    return frozenset(names)


def _alike(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """The same words, give or take a typo in the longer ones."""
    return "".join(a) == "".join(b) or len(a) == len(b) and all(
        x == y or min(len(x), len(y)) >= 4 and difflib.SequenceMatcher(None, x, y).ratio() >= 0.8
        for x, y in zip(a, b))


def same_title(a: str, b: str) -> int:
    """SAME, EDITION (the same book, perhaps another edition), MAYBE (one title says more than the other) or OTHER."""
    words_a, parts_a, numbers_a, series_a = _title_key(a)
    words_b, parts_b, numbers_b, series_b = _title_key(b)
    if series_a and series_b and series_a != series_b:
        return OTHER
    if "".join(words_a) == "".join(words_b):
        return SAME
    if numbers_a and numbers_b and numbers_a != numbers_b:
        return OTHER  # another volume
    small, large = sorted((parts_a, parts_b), key=len)
    if not all(any(_alike(p, q) for q in large) for p in small):
        return OTHER
    return EDITION if len(small) == len(large) and numbers_a == numbers_b else MAYBE


def _same_book(title_a: str, subtitle_a: str, title_b: str, subtitle_b: str) -> int:
    level = same_title(f"{title_a}: {subtitle_a}" if subtitle_a else title_a,
                       f"{title_b}: {subtitle_b}" if subtitle_b else title_b)
    if subtitle_a and subtitle_b:
        return level  # "Star Wars" twice, only the subtitle tells them apart
    return max(level, same_title(title_a, title_b))


def similar_books(title: str, authors: str = "", series_number: str = "", subtitle: str = "",
                  any_author: bool = False) -> list[tuple[int, dict]]:
    """Books in the library with this title or one like it, each with how sure that is. The closest first.
    With any_author, the same title by someone else is a MAYBE: online records can name an editor or translator."""
    if not (title or "").strip():
        return []
    names, number = _surnames(authors), _numbers(series_number)
    found = []
    with connect() as conn:
        for r in conn.execute("SELECT * FROM books ORDER BY id"):
            theirs = _surnames(r["authors"])
            same_author = not names or not theirs or bool(names & theirs)
            if not same_author and not any_author:
                continue
            if number and r["series_number"] and _numbers(r["series_number"]) != number:
                continue
            level = _same_book(title, subtitle, r["title"], r["subtitle"])
            if not same_author:
                level = MAYBE if level >= EDITION else OTHER
            if level:
                found.append((level, row_to_dict(r)))
    return sorted(found, key=lambda x: -x[0])


def find_existing(title: str, authors: str = "", isbn13: str = "", isbn10: str = "",
                  series_number: str = "", subtitle: str = "") -> list[dict]:
    """Books already in the library that are this one: the same ISBN, else the same title and author."""
    i13, i10 = normalize_isbns(isbn13, isbn10)
    if i13 or i10:
        with connect() as conn:
            rows = conn.execute(f"SELECT * FROM books WHERE {SAME_ISBN}", (i13, i10)).fetchall()
        if rows:
            return [row_to_dict(r) for r in rows]
    return [b for level, b in similar_books(title, authors, series_number, subtitle) if level == SAME]


def match_for_scan(title: str, authors: str, isbn13: str, isbn10: str, subtitle: str = "") -> dict:
    """Sort what's in the library into: same ISBN, books lacking an ISBN that could be it, other editions of it,
    and other books with a similar title."""
    i13, i10 = normalize_isbns(isbn13, isbn10)
    exact = []
    if i13 or i10:
        with connect() as conn:
            exact = [row_to_dict(r) for r in conn.execute(f"SELECT * FROM books WHERE {SAME_ISBN}", (i13, i10))]
    seen = {b["id"] for b in exact}
    out = {"exact": exact, "candidates": [], "other_editions": [], "similar": []}
    for level, b in similar_books(title, authors, subtitle=subtitle, any_author=True):
        if b["id"] not in seen:
            kind = "candidates" if not (b["isbn13"] or b["isbn10"]) else "other_editions" if level > MAYBE else "similar"
            out[kind].append(b)
    return out


def facets() -> dict:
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
