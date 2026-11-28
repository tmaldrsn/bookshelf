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
def page(server):
    with sync_api.sync_playwright() as p:
        browser = None
        for opts in ({}, {"channel": "chrome"}):
            try:
                browser = p.chromium.launch(**opts)
                break
            except Exception:  # noqa: BLE001 - any launch failure means "no browser here"
                continue
        if browser is None:
            pytest.skip("no Chromium or Chrome available")
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        pg = ctx.new_page()
        pg.js_errors = []
        pg.on("pageerror", lambda e: pg.js_errors.append(str(e)))
        pg.goto(server)
        yield pg
        browser.close()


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
