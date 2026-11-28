"""Browser smoke test: search, add, edit and a typed-ISBN scan against a real server.

Skipped when Playwright or a Chromium/Chrome binary is not available.
"""
from __future__ import annotations

import socket
import threading
import time

import pytest

pytestmark = pytest.mark.e2e

sync_api = pytest.importorskip("playwright.sync_api")

DUNE = "9780441013593"


@pytest.fixture
def server(lookups):
    import uvicorn

    from app.main import app

    lookups.add(DUNE, title="Dune", authors="Frank Herbert", publisher="Ace", published_year="2005")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def browser():
    with sync_api.sync_playwright() as p:
        found = None
        for opts in ({}, {"channel": "chrome"}):
            try:
                found = p.chromium.launch(**opts)
                break
            except Exception:  # noqa: BLE001 - any launch failure means "no browser here"
                continue
        if found is None:
            pytest.skip("no Chromium or Chrome available")
        yield found
        found.close()


def open_page(browser, url, **ctx_opts):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, **ctx_opts)
    pg = ctx.new_page()
    pg.js_errors = []
    pg.on("pageerror", lambda e: pg.js_errors.append(str(e)))
    pg.goto(url)
    return pg


@pytest.fixture
def page(browser, server):
    return open_page(browser, server)


def test_search_add_edit_and_scan(page, server):
    expect = sync_api.expect

    # Empty library: searching says it is not owned.
    page.fill("#q", "dune")
    expect(page.locator(".verdict.none")).to_be_visible()

    # Add a book by hand.
    page.goto(f"{server}/#/add")
    page.fill("#f_title", "Dune")
    page.fill("#f_authors", "Frank Herbert")
    page.click("text=Save book")
    expect(page.locator("h1")).to_have_text("Dune")

    # Edit it.
    page.click("text=Edit")
    page.fill("#f_title", "Dune Revised")
    page.click("text=Save book")
    expect(page.locator("h1")).to_have_text("Dune Revised")

    # Search now finds it.
    page.goto(f"{server}/#/")
    page.fill("#q", "Dune Revised")
    expect(page.locator(".verdict.own")).to_be_visible()

    # Typed-ISBN scan: no camera needed.
    page.goto(f"{server}/#/scan")
    page.fill("#isbnIn", DUNE)
    page.press("#isbnIn", "Enter")
    expect(page.locator("#scanResult .verdict")).to_be_visible()

    # Library lists the book.
    page.goto(f"{server}/#/library")
    expect(page.locator(".grid .gt")).to_have_text("Dune Revised")

    assert page.js_errors == []


def test_library_pages_in_and_shows_the_real_count(browser, server, add):
    for i in range(130):
        add(f"Book {i:03d}")
    pg = open_page(browser, f"{server}/#/library")
    sync_api.expect(pg.locator("#libcount")).to_have_text("130 books")
    pg.wait_for_selector(".grid a")
    pg.mouse.wheel(0, 20000)
    sync_api.expect(pg.locator(".grid a")).to_have_count(130)


def test_added_date_is_shown_in_the_local_timezone(browser, server, add):
    from app import db

    book = add("Late Night")
    with db.connect() as conn:
        conn.execute("UPDATE books SET created_at = '2026-01-15 23:30:00' WHERE id = ?", (book["id"],))
    pg = open_page(browser, f"{server}/#/book/{book['id']}", timezone_id="Pacific/Auckland")  # UTC+13
    sync_api.expect(pg.locator("dl.facts")).to_contain_text("2026-01-16")


def test_isbn_fields_are_checked_as_you_type(page, server):
    page.goto(f"{server}/#/add")
    page.fill("#f_isbn13", "9780441013594")
    sync_api.expect(page.locator("#isbnHint")).to_contain_text("check digit")
    page.fill("#f_isbn13", "9780441013593")
    sync_api.expect(page.locator("#isbnHint")).to_have_text("")
