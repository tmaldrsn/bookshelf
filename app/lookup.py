"""Book metadata lookup (Google Books + Open Library) and cover caching."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import json
import os
import re
import socket
import time
import uuid
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps

from . import db

GOOGLE_KEY = os.environ.get("GOOGLE_BOOKS_API_KEY", "")
HEADERS = {"User-Agent": "bookshelf-home-library/1.0"}
TIMEOUT = httpx.Timeout(10.0, connect=5.0)


_shared: tuple[object, httpx.AsyncClient] | None = None


def _client() -> httpx.AsyncClient:
    """One HTTP client (and its connection pool) per event loop, reused by every lookup. Never close it."""
    global _shared
    loop = asyncio.get_running_loop()
    if _shared is None or _shared[0] is not loop:
        _shared = (loop, httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True))
    return _shared[1]


_google_blocked_until = 0.0   # monotonic time; Google Books is skipped until then after a 429
GOOGLE_BACKOFF_SECONDS = 600


# ---------- Google Books ----------

def _from_google(item: dict) -> dict:
    v = item.get("volumeInfo", {})
    ids = {i.get("type"): i.get("identifier", "") for i in v.get("industryIdentifiers", [])}
    images = v.get("imageLinks", {})
    cover = images.get("thumbnail") or images.get("smallThumbnail") or ""
    if cover:
        # Bigger image, https, no page-curl effect.
        cover = cover.replace("http://", "https://").replace("&edge=curl", "").replace("zoom=1", "zoom=2")
    return {
        "title": v.get("title", ""),
        "subtitle": v.get("subtitle", ""),
        "authors": ", ".join(v.get("authors", [])),
        "isbn13": ids.get("ISBN_13", ""),
        "isbn10": ids.get("ISBN_10", ""),
        "publisher": v.get("publisher", ""),
        "published_year": (v.get("publishedDate") or "")[:4],
        "page_count": v.get("pageCount"),
        "description": re.sub(r"<[^>]+>", "", v.get("description", "")),
        "categories": v.get("categories", []),
        "cover_url": cover,
        "source": "Google Books",
    }


async def google_search(client: httpx.AsyncClient, query: str, limit: int = 5) -> list[dict]:
    global _google_blocked_until
    if time.monotonic() < _google_blocked_until:
        return []
    params = {"q": query, "maxResults": limit, "printType": "books"}
    if GOOGLE_KEY:
        params["key"] = GOOGLE_KEY
    try:
        r = await client.get("https://www.googleapis.com/books/v1/volumes", params=params)
        if r.status_code == 429:
            _google_blocked_until = time.monotonic() + GOOGLE_BACKOFF_SECONDS
            return []
        r.raise_for_status()
        return [_from_google(i) for i in r.json().get("items", [])]
    except (httpx.HTTPError, ValueError):
        return []


# ---------- Open Library ----------

OL_FIELDS = ("key,title,subtitle,author_name,isbn,first_publish_year,publisher,cover_i,"
             "number_of_pages_median,subject")


def _from_openlibrary(doc: dict, prefer_isbn: str = "") -> dict:
    isbns = doc.get("isbn", []) or []
    i13 = prefer_isbn if len(prefer_isbn) == 13 else next((i for i in isbns if len(i) == 13), "")
    i10 = prefer_isbn if len(prefer_isbn) == 10 else next((i for i in isbns if len(i) == 10), "")
    cover = f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg" if doc.get("cover_i") else ""
    return {
        "title": doc.get("title", ""),
        "subtitle": doc.get("subtitle", ""),
        "authors": ", ".join(doc.get("author_name", [])[:3]),
        "isbn13": i13,
        "isbn10": i10,
        "publisher": (doc.get("publisher") or [""])[0],
        "published_year": str(doc.get("first_publish_year") or ""),
        "page_count": doc.get("number_of_pages_median"),
        "description": "",
        "categories": (doc.get("subject") or [])[:5],
        "cover_url": cover,
        "source": "Open Library",
    }


async def openlibrary_search(client: httpx.AsyncClient, *, title: str = "", author: str = "",
                             isbn: str = "", q: str = "", limit: int = 5) -> list[dict]:
    params: dict = {"limit": limit, "fields": OL_FIELDS}
    if isbn:
        params["isbn"] = isbn
    elif q:
        params["q"] = q
    else:
        params["title"] = title
        if author:
            params["author"] = author
    try:
        r = await client.get("https://openlibrary.org/search.json", params=params)
        r.raise_for_status()
        return [_from_openlibrary(d, isbn) for d in r.json().get("docs", [])]
    except (httpx.HTTPError, ValueError):
        return []


async def openlibrary_works_by(client: httpx.AsyncClient, author: str, limit: int = 12) -> list[dict]:
    """Newest-first works by an author (B48). Empty on any failure."""
    params = {"author": author, "sort": "new", "limit": limit,
              "fields": "key,title,author_name,first_publish_year,cover_i"}
    try:
        r = await client.get("https://openlibrary.org/search.json", params=params)
        r.raise_for_status()
        return r.json().get("docs", [])
    except (httpx.HTTPError, ValueError):
        return []


# ---------- combined lookups ----------

# Fields that belong to one physical edition. A work-level search hit must never supply these.
EDITION_KEYS = ("publisher", "published_year", "page_count")
BLANK_BOOK = {"title": "", "subtitle": "", "authors": "", "publisher": "", "published_year": "",
              "page_count": None, "description": "", "categories": [], "cover_url": "", "source": ""}


def _merge(primary: dict, secondary: dict | None, skip: tuple[str, ...] = ()) -> dict:
    """Fill blanks in primary from secondary, leaving out the keys in skip."""
    if not secondary:
        return primary
    out = dict(primary)
    for k, v in secondary.items():
        if k not in skip and not out.get(k) and v:
            out[k] = v
    return out


def _title_close(a: str, b: str) -> bool:
    wa, wb = set(re.findall(r"\w+", a.lower())), set(re.findall(r"\w+", b.lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


async def openlibrary_edition(client: httpx.AsyncClient, isbn: str) -> dict | None:
    """Exact-edition record (publisher, pages, year, cover) for one ISBN."""
    try:
        r = await client.get(f"https://openlibrary.org/isbn/{isbn}.json")
        if r.status_code != 200:
            return None
        e = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    year = re.search(r"\d{4}", e.get("publish_date", "") or "")
    covers = [c for c in e.get("covers", []) if c and c > 0]
    return {
        "title": e.get("title", ""),
        "subtitle": e.get("subtitle", ""),
        "publisher": (e.get("publishers") or [""])[0],
        "published_year": year.group(0) if year else "",
        "page_count": e.get("number_of_pages"),
        "cover_url": f"https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg" if covers else "",
        "source": "Open Library",
    }


CACHE_SECONDS = 30 * 24 * 3600


async def lookup_isbn(isbn: str) -> dict | None:
    isbn = db.clean_isbn(isbn)
    if len(isbn) not in (10, 13):
        return None
    cached = await asyncio.to_thread(db.cache_get, isbn, CACHE_SECONDS)
    if cached:
        return json.loads(cached)
    client = _client()
    g, o, ed = await asyncio.gather(
        google_search(client, f"isbn:{isbn}", 1),
        openlibrary_search(client, isbn=isbn, limit=1),
        openlibrary_edition(client, isbn),
    )
    # Edition fields (publisher, year, pages) come only from Google Books or Open Library's exact-edition
    # record. Open Library's search returns the *work*, whose publisher, first-publication year and median page
    # count describe some other edition, so it may only fill title, authors, categories and cover.
    best = _merge(g[0], ed) if g else ed
    work = o[0] if o else None
    if best:
        best = _merge(best, work, skip=EDITION_KEYS)
    elif work:
        best = {k: v for k, v in work.items() if k not in EDITION_KEYS}
    if not best:
        return None
    best = {**BLANK_BOOK, **best}
    # Make sure the scanned ISBN wins over whatever edition the API picked.
    best["isbn13"], best["isbn10"] = db.normalize_isbns(isbn, None)
    await asyncio.to_thread(db.cache_put, isbn, json.dumps(best))
    return best


async def lookup_title(title: str, author: str = "", limit: int = 5) -> list[dict]:
    query = f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
    client = _client()
    g, o = await asyncio.gather(
        google_search(client, query, limit),
        openlibrary_search(client, title=title, author=author, limit=limit),
    )
    if not g and not o and author:
        # Spine text can mangle author names; retry with the title only.
        g = await google_search(client, f'intitle:"{title}"', limit)
    results = []
    for item in g:
        twin = next((x for x in o if _title_close(x["title"], item["title"])), None)
        results.append(_merge(item, twin))
    for item in o:
        if not any(_title_close(item["title"], r["title"]) and item["authors"][:10] == r["authors"][:10]
                   for r in results):
            results.append(item)
    return results[:limit]


async def lookup_query(q: str, limit: int = 8) -> list[dict]:
    """Free-text lookup for the manual 'add a book' form."""
    clean = db.clean_isbn(q)
    if len(clean) in (10, 13) and re.fullmatch(r"[0-9Xx\-\s]+", q.strip()):
        hit = await lookup_isbn(clean)
        return [hit] if hit else []
    client = _client()
    g, o = await asyncio.gather(google_search(client, q, limit), openlibrary_search(client, q=q, limit=limit))
    results = list(g)
    for item in o:
        if not any(_title_close(item["title"], r["title"]) for r in results):
            results.append(item)
    return results[:limit]


async def enrich(title: str, authors: list[str], isbn: str = "") -> dict | None:
    """Best metadata match for a book known only by title/author (used by the importer)."""
    if isbn:
        hit = await lookup_isbn(isbn)
        if hit:
            return hit
    author = authors[0] if authors else ""
    results = await lookup_title(title, author, limit=5)
    if not results:
        return None
    # Prefer a result whose title really matches and that has an ISBN and cover.
    def score(r: dict) -> float:
        s = 2.0 if _title_close(r["title"], title) else 0.0
        if author and author.split()[-1].lower() in r["authors"].lower():
            s += 1.5
        s += 0.5 if r.get("isbn13") else 0
        s += 0.3 if r.get("cover_url") else 0
        return s
    return max(results, key=score)


# ---------- covers ----------

def _save_cover_bytes(data: bytes) -> str:
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    if img.width < 20 or img.height < 20:
        raise ValueError("image too small (probably a placeholder)")
    img.thumbnail((800, 1200))
    name = f"{uuid.uuid4().hex}.jpg"
    img.save(db.COVERS_DIR / name, "JPEG", quality=85)
    return name


MAX_COVER_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5


async def _is_public(host: str) -> bool:
    """True only when every address this host resolves to is a public one: never loopback, private, link-local
    (including the cloud metadata address) or reserved ranges."""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


async def _fetch_image(url: str) -> bytes | None:
    """GET an image from a public http(s) address. Redirects are followed by hand so every hop is checked; only
    image content types are accepted, and the body is cut off at MAX_COVER_BYTES. Returns None on any refusal."""
    client = _client()
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or not await _is_public(parts.hostname):
            return None
        async with client.stream("GET", url, follow_redirects=False) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers.get("location", ""))
                continue
            if r.status_code != 200:
                return None
            if not r.headers.get("content-type", "").split(";")[0].strip().lower().startswith("image/"):
                return None
            try:
                if int(r.headers.get("content-length") or 0) > MAX_COVER_BYTES:
                    return None
            except ValueError:
                return None
            body = bytearray()
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_COVER_BYTES:
                    return None
            return bytes(body)
    return None


async def download_cover(url: str) -> str:
    """Fetch a remote cover and cache it locally. Returns the filename or ''. Safe against being pointed at the
    server's own network (B59): see _fetch_image."""
    if not url.startswith(("http://", "https://")):
        return ""
    if "covers.openlibrary.org" in url and "default=false" not in url:
        url += ("&" if "?" in url else "?") + "default=false"
    try:
        data = await _fetch_image(url)
        return await asyncio.to_thread(_save_cover_bytes, data) if data else ""
    except Exception:  # noqa: BLE001 - a cover that can't be fetched is simply skipped
        return ""


def save_uploaded_cover(data: bytes) -> str:
    return _save_cover_bytes(data)


def delete_cover(name: str) -> None:
    if name and "/" not in name and "\\" not in name:
        (db.COVERS_DIR / name).unlink(missing_ok=True)
