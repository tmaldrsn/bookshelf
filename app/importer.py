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
import json
import re
import sys
from pathlib import Path

from . import db, lookup

ALIASES = {
    "author": "authors", "isbn": "isbn13", "year": "published_year", "pages": "page_count",
    "isbn-13": "isbn13", "isbn_13": "isbn13", "book_#": "series_number", "shelf": "location",
    "edition_details": "edition", "tag": "tags", "genre": "tags", "publisher_name": "publisher",
    "edition_notes": "edition", "bought_from": "purchased_from", "store": "purchased_from",
    "date_purchased": "purchased_at", "purchase_date": "purchased_at", "first_edition": "first_printing",
}


def _dupes(row: dict) -> list[dict]:
    # Only an ISBN match is a duplicate when the row has an ISBN; a different ISBN is another edition.
    return db.duplicates(row["title"], row.get("authors", ""), row.get("isbn13", ""), row.get("isbn10", ""))[
        "duplicates"]


def load_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("books", [])
        rows = data
    else:
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    return [normalize_row(r) for r in rows if isinstance(r, dict)]


def normalize_row(raw: dict) -> dict:
    row: dict = {}
    for key, value in raw.items():
        k = ALIASES.get(key.strip().lower().replace(" ", "_"), key.strip().lower().replace(" ", "_"))
        if value is None or value == "":
            continue
        if k == "authors" and isinstance(value, list):
            value = ", ".join(value)
        if k == "tags" and isinstance(value, str):
            value = [t for t in re.split(r"[;,]", value) if t.strip()]
        if k in ("page_count", "copies"):
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
        if k == "price":
            try:
                value = db._clean_price(value)
            except ValueError:
                continue   # a price we can't read is dropped rather than failing the whole row
        row[k] = value
    out = {k: v for k, v in row.items() if k in db.FIELDS}
    conf = str(raw.get("confidence", "") or raw.get("read_confidence", "")).strip().lower()
    if conf in ("high", "medium", "low"):
        out["tags"] = [*out.get("tags", []), f"read:{conf}"]
    return out


def _surname(authors: str) -> str:
    words = re.findall(r"\w+", authors.lower())
    return words[-1] if words else ""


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


def _same_book_in_file(row: dict, earlier: list[dict]) -> bool:
    """Is this row a duplicate of a row already accepted from the same file? Same rule as db.duplicates():
    same ISBN is the same edition; a different ISBN is another edition; with no ISBN, look-alikes count."""
    i13, i10 = db.normalize_isbns(row.get("isbn13"), row.get("isbn10"))
    main = " ".join(db._words(db._main_title(row["title"])))
    surname = (db._words(row.get("authors", "")) or [""])[-1]
    for e in earlier:
        e13, e10 = db.normalize_isbns(e.get("isbn13"), e.get("isbn10"))
        if (i13 or i10) and (e13 or e10):
            if (i13 and i13 == e13) or (i10 and i10 == e10):
                return True
            continue
        if " ".join(db._words(db._main_title(e["title"]))) != main:
            continue
        e_surname = (db._words(e.get("authors", "")) or [""])[-1]
        if not surname or not e_surname or surname == e_surname:
            return True
    return False


CONCURRENCY = 4   # online lookups in flight at once


async def import_rows(rows: list[dict], *, enrich: bool, dry_run: bool,
                      owner: str = "", location: str = "", full: bool = False) -> dict:
    """Import in file order. Online lookups run four at a time; inserts still happen one by one in file order, and a
    dry run counts duplicates inside the file exactly as a real run would."""
    stats = {"added": 0, "skipped": 0, "enriched": 0, "unmatched": 0}

    # 1. Tidy every row (no network).
    for row in rows:
        if not row.get("title"):
            continue
        try:
            row["isbn13"], row["isbn10"], _ = db.resolve_isbns(row.get("isbn13"), row.get("isbn10"))
        except db.IsbnError as e:
            print(f"  ! ignoring invalid ISBN for {row['title']}: {e}")
            row.pop("isbn13", None)
            row.pop("isbn10", None)
        if owner:
            row.setdefault("owner", owner)
        if location:
            row.setdefault("location", location)

    # 2. Look up details for the rows that need it, concurrently. Rows already in the library are not looked up.
    results: dict[int, tuple[dict, str, str]] = {}
    if enrich:
        sem = asyncio.Semaphore(CONCURRENCY)

        async def lookup_one(i: int, row: dict) -> None:
            async with sem:
                results[i] = await _enrich(row, full)

        await asyncio.gather(*(lookup_one(i, r) for i, r in enumerate(rows) if r.get("title") and not _dupes(r)))

    # 3. Decide and insert, in file order.
    accepted: list[dict] = []
    for i, row in enumerate(rows):
        if not row.get("title"):
            print("  ! skipped a row with no title")
            stats["skipped"] += 1
            continue
        label = f"{row['title']}" + (f" — {row['authors']}" if row.get("authors") else "")
        if _dupes(row) or _same_book_in_file(row, accepted):
            print(f"  = already have: {label}")
            stats["skipped"] += 1
            continue

        note = ""
        if i in results:
            fill, note, conf = results[i]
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
            if row.get("isbn13") and (_dupes(row) or _same_book_in_file(row, accepted)):
                print(f"  = already have: {label}")
                stats["skipped"] += 1
                continue

        print(f"  + {label}" + (f"  [{note}]" if note else ""))
        stats["added"] += 1
        accepted.append(row)
        if dry_run:
            continue
        if row.get("cover_url", "").startswith("http"):
            name = await lookup.download_cover(row["cover_url"])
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
    rows = load_rows(args.file)
    print(f"Read {len(rows)} rows from {args.file}" + (" (dry run)" if args.dry_run else ""))
    stats = asyncio.run(import_rows(rows, enrich=args.enrich or args.full, dry_run=args.dry_run,
                                    owner=args.owner, location=args.location, full=args.full))
    print(f"\nAdded {stats['added']}, skipped {stats['skipped']} duplicates"
          + (f", enriched {stats['enriched']}, no online match for {stats['unmatched']}" if args.enrich else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
