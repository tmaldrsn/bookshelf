"""Bulk import books from a JSON or CSV file.

    uv run python -m app.importer books.json [--enrich] [--dry-run] [--owner Me] [--location "Study"]

JSON: a list of objects. CSV: a header row. Recognised columns (all optional except title):
title, subtitle, authors (or author), isbn / isbn13 / isbn10, publisher, published_year (or year),
series, series_number, edition, format, page_count, description, owner, location, tags
(comma or semicolon separated), notes, cover_url, copies.

Rows already in the library (same ISBN, or the same title and author) are skipped.

CSV may also have a "confidence" column (high/medium/low: how sure the spine was read); it becomes a
read:<level> tag. With --enrich, each book also gets a match:<level> tag for the online match.

--enrich looks each book up online to fill in blanks:
  * with an ISBN: everything (edition-accurate);
  * title only: just description and cover. ISBN, publisher and year are NOT guessed, because a
    title search can return a different edition than the one you own. Scan the barcode in the
    app later to fill those in for the real edition.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import datetime
import io
import json
import re
import sys
from pathlib import Path

from . import db, lookup

ALIASES = {
    "author": "authors", "isbn": "isbn13", "year": "published_year", "pages": "page_count",
    "isbn-13": "isbn13", "isbn_13": "isbn13", "book_#": "series_number", "shelf": "location",
    "edition_details": "edition", "tag": "tags", "genre": "tags", "publisher_name": "publisher", "edition_notes": "edition",
    "number_of_pages": "page_count", "year_published": "published_year", "binding": "format", "date_read": "read_at",
    "date_added": "created_at",
}
TEXT_FIELDS = [f for f in db.FIELDS if f not in ("page_count", "tags", "copies", "cover_file")]


def _dupes(row: dict) -> list[dict]:
    found = db.find_existing(row["title"], row.get("authors", ""), row.get("isbn13", ""), row.get("isbn10", ""),
                             row.get("series_number", ""), row.get("subtitle", ""))
    if found and row.get("isbn13"):
        # A different ISBN means a different edition you also own. A record without one is the same book, not scanned yet.
        i13, i10 = db.normalize_isbns(row.get("isbn13", ""), row.get("isbn10", ""))
        found = [d for d in found if (i13 and d["isbn13"] == i13) or (i10 and not d["isbn13"] and d["isbn10"] == i10)
                 or not (d["isbn13"] or d["isbn10"])]
    return found


def _unsure(row: dict) -> str:
    """A note about a book that is kept, though the library has one that could be the same. '' if there is none."""
    for _, b in db.similar_books(row["title"], row.get("authors", ""), row.get("series_number", ""),
                                 row.get("subtitle", ""), any_author=True):
        if not (row.get("isbn13") and b["isbn13"]):  # two ISBNs settle it
            by = f" by {b['authors']}" if b["authors"] else ""
            return f"{row['title']}: kept next to “{b['title']}”{by}, which could be the same book"
    return ""


def decode(data: bytes) -> str:
    """Text of an import file. Excel's plain "CSV" on Windows is cp1252, its "Unicode Text" UTF-16."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def encoding_note(data: bytes) -> str:
    """A warning if the file's letters had to be guessed, else ''."""
    try:
        data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")
        return ""
    except UnicodeDecodeError:
        return "The file isn't UTF-8, so its accents were read as Western European. If they look wrong, save it as \"CSV UTF-8\""


def _check_quotes(text: str, delimiter: str) -> None:
    """A quote that is never closed turns all the books after it into one long title."""
    end = "end-of-file"
    last = None
    for last in csv.reader(io.StringIO(f"{text.rstrip()}\n{end}", newline=""), delimiter=delimiter):
        pass
    if last != [end]:
        start = next((cell for cell in last or [] if end in cell), "").strip().splitlines()[0][:40]
        raise ValueError(f'a quote (") is opened but never closed, before “{start}”')


def _read_table(text: str, is_json: bool) -> list[dict]:
    """The rows as they are in the file."""
    if is_json:
        data = json.loads(text.lstrip("\ufeff"))
        if isinstance(data, dict):
            data = data.get("books", [])
        rows = data
    else:
        text = text.lstrip("\ufeff")
        header = text.partition("\n")[0]
        delimiter = max(",;\t", key=header.count)  # Excel uses ; in much of Europe
        try:
            _check_quotes(text, delimiter)
            rows = list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))
        except csv.Error as e:
            raise ValueError(str(e)) from e
    return [r for r in rows if isinstance(r, dict)]


def parse_rows(text: str, is_json: bool) -> list[dict]:
    return [normalize_row(r) for r in _read_table(text, is_json)]


def _column(name: str) -> str:
    key = name.strip().lower().replace(" ", "_")
    return ALIASES.get(key, key)


def unused_columns(text: str, is_json: bool) -> list[str]:
    """Columns with something in them that the import has no place for."""
    known = {*db.FIELDS, "id", "created_at", "confidence", "read_confidence"}
    return list(dict.fromkeys(name for row in _read_table(text, is_json) for name, value in row.items()
                              if isinstance(name, str) and value not in (None, "", []) and _column(name) not in known))


def load_rows(path: Path) -> tuple[list[dict], list[str], str]:
    """The rows of a file, the names of the columns that aren't used, and a note about its encoding."""
    data = path.read_bytes()
    text, is_json = decode(data), path.suffix.lower() == ".json"
    return parse_rows(text, is_json), unused_columns(text, is_json), encoding_note(data)


def _read_date(text: str) -> str:
    """YYYY-MM-DD, or '' when the text isn't a date or could be two (03/04/2025)."""
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", text.strip())
    if m:
        y, mo, d = map(int, m.groups())
    elif m := re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?!\d)", text.strip()):
        a, b, y = map(int, m.groups())
        if a <= 12 and b <= 12 and a != b:
            return ""
        mo, d = (b, a) if a > 12 else (a, b)
    else:
        return ""
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def normalize_row(raw: dict) -> dict:
    row: dict = {}
    unread_date = ""
    for key, value in raw.items():
        if not isinstance(key, str):
            continue  # cells beyond the last header
        k = _column(key)
        if value is None or value == "":
            continue
        if k in TEXT_FIELDS and isinstance(value, list):
            value = ", ".join(str(v.get("name", v) if isinstance(v, dict) else v) for v in value if v not in (None, ""))
        if k == "tags":
            value = [str(t) for t in (value if isinstance(value, list) else re.split(r"[;,]", str(value))) if str(t).strip()]
        if k in ("page_count", "copies"):
            try:
                value = int(float(value))
            except (TypeError, ValueError, OverflowError):
                continue
            if not 0 < value < 1_000_000:
                continue
        elif k == "read_at":
            date = _read_date(str(value))
            if not date:
                unread_date = str(value).strip()
                continue
            value = date
        elif k in TEXT_FIELDS and not isinstance(value, str):
            value = str(value)
        row[k] = value
    out = {k: v for k, v in row.items() if k in db.FIELDS}
    if added := _read_date(str(row.get("created_at", ""))):
        time = re.search(r"\d\d:\d\d:\d\d", str(row["created_at"]))
        # Noon, so that it's the same day in every time zone.
        out["created_at"] = f"{added} {time[0] if time else '12:00:00'}"
    if unread_date:
        out["notes"] = f"{out.get('notes', '')}\nRead: {unread_date}".strip()
    conf = str(raw.get("confidence", "") or raw.get("read_confidence", "")).strip().lower()
    if conf in ("high", "medium", "low"):
        out["tags"] = [*out.get("tags", []), f"read:{conf}"]
    return out


def _drop_damaged_isbns(row: dict) -> str:
    """Blank ISBNs that can't be real (Excel turns them into 9.78014E+12), else unrelated books look the same.
    Returns a warning, or ''."""
    for k in ("isbn13", "isbn10"):
        if not db.clean_isbn(str(row.get(k, ""))):
            row.pop(k, None)  # Goodreads writes ="" for none
    bad = [str(row[k]) for k in ("isbn13", "isbn10") if row.get(k) and not db.valid_isbn(db.clean_isbn(str(row[k])))]
    if not bad:
        return ""
    for k in ("isbn13", "isbn10"):
        if str(row.get(k, "")) in bad:
            del row[k]
    return f"{row['title']}: {' / '.join(bad)} is not a valid ISBN, left blank"


def _surname(authors: str) -> str:
    words = re.findall(r"\w+", authors.lower())
    return words[-1] if words else ""


RETRY_SECONDS = 3


def _say(line: str) -> None:
    """Print, also where the output can't show every letter. A server started by a script may know only ASCII, and an
    import must not stop because of that."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(line.encode(encoding, "replace").decode(encoding))


FULL_KEYS = ("title", "subtitle", "authors", "isbn13", "isbn10", "publisher",
             "published_year", "page_count", "description", "cover_url")


def _words(t: str) -> set[str]:
    return set(re.findall(r"\w+", t.lower()))


async def _enrich(row: dict, full: bool = False) -> tuple[dict, str, str]:
    """Return (fields to fill in, note, match confidence: high/medium/none)."""
    isbn = row.get("isbn13") or row.get("isbn10") or ""
    if isbn and db.valid_isbn(db.clean_isbn(isbn)):
        meta = await lookup.lookup_isbn(isbn)
        if not meta:
            return {}, "ISBN not found online", "none"
        return {k: meta.get(k) for k in FULL_KEYS}, f"matched by ISBN ({meta['source']})", "high"

    authors = row.get("authors", "")
    meta = await lookup.enrich(row["title"], [a.strip() for a in authors.split(",") if a.strip()][:1])
    if not meta or not lookup._title_close(meta["title"], row["title"]):
        return {}, "no online match", "none"
    author_ok = None
    if authors and _surname(authors):
        author_ok = _surname(authors) in meta.get("authors", "").lower()
        if not author_ok:
            return {}, "no online match (author differs)", "none"
    a, b = _words(meta["title"]), _words(row["title"])
    conf = "high" if author_ok and len(a & b) / len(a | b) >= 0.8 else "medium"
    keys = FULL_KEYS if full else ("description", "cover_url")
    fill = {k: meta.get(k) for k in keys}
    if full:
        # Keep the title/authors as read from the spine; they're what the user sees on the shelf.
        fill.pop("title", None)
        if authors:
            fill.pop("authors", None)
    return fill, f"{'full details' if full else 'description/cover'} from title match ({meta['source']}), {conf}", conf


async def import_rows(rows: list[dict], *, dry_run: bool, **options) -> dict:
    if not dry_run:
        return await _import_rows(rows, dry_run=False, **options)
    # Really import, into a throwaway copy: that also finds books listed twice in the file.
    with db.scratch_copy():
        return await _import_rows(rows, dry_run=True, **options)


async def _import_rows(rows: list[dict], *, enrich: bool, dry_run: bool,
                       owner: str = "", location: str = "", full: bool = False) -> dict:
    stats = {"added": 0, "skipped": 0, "enriched": 0, "unmatched": 0, "warnings": [], "skipped_titles": []}
    sem = asyncio.Semaphore(4)

    for row in rows:
        await asyncio.sleep(0)  # a long file must not keep the other phone waiting
        if not row.get("title"):
            _say("  ! skipped a row with no title")
            stats["skipped"] += 1
            stats["skipped_titles"].append("(a row without a title)")
            continue
        row.setdefault("owner", owner) if owner else None
        row.setdefault("location", location) if location else None
        label = row["title"] + (f": {row['subtitle']}" if row.get("subtitle") else "") + (f" — {row['authors']}" if row.get("authors") else "")

        if warning := _drop_damaged_isbns(row):
            _say(f"  ! {warning}")
            stats["warnings"].append(warning)
        dupes = _dupes(row)
        if dupes:
            _say(f"  = already have: {label}")
            stats["skipped"] += 1
            stats["skipped_titles"].append(label)
            continue

        note = ""
        if enrich:
            async with sem:
                try:
                    fill, note, conf = await _enrich(row, full)
                except lookup.Unavailable:
                    # Once more, then stop: a book added bare now is skipped as a duplicate next time.
                    await asyncio.sleep(RETRY_SECONDS)
                    fill, note, conf = await _enrich(row, full)
            if full or conf != "none":
                row["tags"] = [*row.get("tags", []), f"match:{conf}"]
            for k, v in fill.items():
                if v and not row.get(k):
                    row[k] = v
            if fill:
                stats["enriched"] += 1
            else:
                stats["unmatched"] += 1
            # Filling in an ISBN can reveal a duplicate we couldn't see before.
            if row.get("isbn13") and _dupes(row):
                _say(f"  = already have: {label}")
                stats["skipped"] += 1
                stats["skipped_titles"].append(label)
                continue

        _say(f"  + {label}" + (f"  [{note}]" if note else ""))
        if warning := _unsure(row):
            _say(f"    ! {warning}")
            stats["warnings"].append(warning)
        stats["added"] += 1
        if not dry_run and row.get("cover_url", "").startswith("http"):
            name = await lookup.download_cover(row["cover_url"])
            if _dupes(row):  # added on the other phone while the cover was loading
                lookup.delete_cover(name)
                _say(f"  = already have: {label}")
                stats["added"] -= 1
                stats["skipped"] += 1
                stats["skipped_titles"].append(label)
                continue
            if name:
                row["cover_file"] = name
        db.create_book(row)
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import books from a JSON or CSV file")
    ap.add_argument("file", type=Path)
    ap.add_argument("--enrich", action="store_true", help="look up missing details online")
    ap.add_argument("--full", action="store_true",
                    help="with --enrich: fill ISBN, publisher, year, pages etc. from the best title match "
                         "(may be a different edition than yours); tags each book match:high/medium/none")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
    ap.add_argument("--owner", default="", help="default owner for rows without one")
    ap.add_argument("--location", default="", help="default location for rows without one")
    args = ap.parse_args(argv)

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252
    db.init()
    try:
        rows, unused, note = load_rows(args.file)
    except (OSError, ValueError) as e:
        print(f"Could not read {args.file}: {e}", file=sys.stderr)
        return 1
    print(f"Read {len(rows)} rows from {args.file}" + (" (dry run)" if args.dry_run else ""))
    if note:
        print(f"  ! {note}")
    if unused:
        print(f"  ! columns that are not used: {', '.join(unused)}")
    try:
        stats = asyncio.run(import_rows(rows, enrich=args.enrich or args.full, dry_run=args.dry_run,
                                        owner=args.owner, location=args.location, full=args.full))
    except lookup.Unavailable as e:
        print(f"\nStopped: {e}. What is listed above is done. Run the same command again to continue,"
              " or leave out --enrich to import without online details.", file=sys.stderr)
        return 1
    print(f"\nAdded {stats['added']}, skipped {stats['skipped']} (already in the library, or no title)"
          + (f", enriched {stats['enriched']}, no online match for {stats['unmatched']}" if args.enrich else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
