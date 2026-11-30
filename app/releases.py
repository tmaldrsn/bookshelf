"""New releases by authors you own (B48).

Once a week, while the app is running, ask Open Library for recent books by authors who have several titles in the
library. Anything not already owned, wished for or dismissed becomes a suggestion on the home screen. No extra
service, no key: it runs inside the app process and every failure is swallowed (this is a nicety, never a blocker).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import date

from . import db, lookup

log = logging.getLogger("bookshelf.releases")

MIN_BOOKS = 3                    # an author needs this many titles in the library to be followed
MAX_AUTHORS = 25                 # per check, most-owned first, to stay polite to Open Library
CHECK_EVERY = 7 * 24 * 3600      # seconds between automatic checks
RECENT_YEARS = 1                 # "new" means first published this year or last year
PAUSE = 1.0                      # seconds between authors


def enabled() -> bool:
    return os.environ.get("BOOKSHELF_RELEASE_CHECK", "1") != "0"


def followed_authors() -> list[tuple[str, int]]:
    """(author, books owned) for authors with at least MIN_BOOKS titles, most-owned first."""
    counts: dict[str, int] = {}
    with db.connect() as conn:
        for (authors,) in conn.execute("SELECT authors FROM books WHERE authors != ''"):
            first = db._first_author(authors)
            if first:
                counts[first] = counts.get(first, 0) + 1
    ranked = sorted(((a, n) for a, n in counts.items() if n >= MIN_BOOKS), key=lambda kv: (-kv[1], kv[0]))
    return ranked[:MAX_AUTHORS]


async def _recent_by(client, author: str) -> list[dict]:
    docs = await lookup.openlibrary_works_by(client, author)
    surname = (db._tokens(author) or [""])[-1]
    floor = date.today().year - RECENT_YEARS
    out = []
    for d in docs:
        year = d.get("first_publish_year") or 0
        names = " ".join(d.get("author_name") or [])
        if year >= floor and d.get("title") and d.get("key") and surname in db._tokens(names):
            out.append(d)
    return out


def _already_have(title: str, author: str) -> bool:
    return (db.search(title, 1)["verdict"] == "owned"
            or bool(db.find_wishes(title, author))
            or db.release_known(title, author))


async def check() -> int:
    """Look for new releases now. Returns how many new suggestions were stored."""
    client = lookup._client()
    found = 0
    for author, _ in await asyncio.to_thread(followed_authors):
        try:
            works = await _recent_by(client, author)
        except Exception:  # noqa: BLE001 - one author failing must not stop the rest
            log.exception("release lookup failed for %s", author)
            continue
        for w in works:
            if await asyncio.to_thread(_already_have, w["title"], author):
                continue
            cover = f"https://covers.openlibrary.org/b/id/{w['cover_i']}-L.jpg" if w.get("cover_i") else ""
            year = str(w["first_publish_year"])
            if await asyncio.to_thread(db.add_release, w["key"], w["title"], author, year, cover):
                found += 1
        await asyncio.sleep(PAUSE)
    await asyncio.to_thread(db.set_setting, "release_check_at", str(int(time.time())))
    return found


def due() -> bool:
    try:
        last = int(db.get_setting("release_check_at", "0"))
    except ValueError:
        last = 0
    return time.time() - last >= CHECK_EVERY


async def run_forever() -> None:
    """Started with the app: check when it is due, then look again every few hours."""
    await asyncio.sleep(30)   # let the app finish starting first
    while True:
        try:
            if due():
                found = await check()
                log.info("release check done, %d new suggestions", found)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("release check failed")
        await asyncio.sleep(6 * 3600)
