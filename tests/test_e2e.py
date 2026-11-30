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


def open_page(browser, url, init_script=None, **ctx_opts):
    # Playwright's wait_for_function evaluates strings with eval(), which the app's Content-Security-Policy forbids,
    # so the policy is bypassed here; the one test about the policy itself opts back in.
    ctx_opts.setdefault("bypass_csp", True)
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, **ctx_opts)
    if init_script:
        ctx.add_init_script(init_script)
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


# A camera that takes 600 ms to start, and counts the tracks that are still live.
FAKE_CAMERA = """
window.__tracks = [];
window.__live = () => window.__tracks.filter((t) => t.readyState === 'live').length;
navigator.mediaDevices.getUserMedia = async () => {
  await new Promise((r) => setTimeout(r, 600));
  const c = document.createElement('canvas'); c.width = 320; c.height = 240;
  c.getContext('2d').fillRect(0, 0, 50, 50);
  const s = c.captureStream(10);
  s.getTracks().forEach((t) => window.__tracks.push(t));
  return s;
};
"""


def set_hidden(page, hidden):
    page.evaluate(
        "(h) => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => h});"
        " document.dispatchEvent(new Event('visibilitychange')); }", hidden)


def test_camera_is_released_when_you_leave_scan_while_it_is_still_starting(browser, server):
    pg = open_page(browser, f"{server}/#/scan", init_script=FAKE_CAMERA)
    pg.wait_for_timeout(100)                 # getUserMedia is still pending
    pg.goto(f"{server}/#/library")
    pg.wait_for_timeout(1500)                # long enough for the late start to finish
    assert pg.evaluate("window.__live()") == 0
    assert pg.js_errors == []


def test_camera_turns_off_in_the_background_and_back_on(browser, server):
    pg = open_page(browser, f"{server}/#/scan", init_script=FAKE_CAMERA)
    pg.wait_for_function("window.__live() === 1")
    set_hidden(pg, True)
    pg.wait_for_function("window.__live() === 0")
    set_hidden(pg, False)
    pg.wait_for_function("window.__live() === 1")


def test_scan_offers_to_attach_the_isbn_to_the_other_copy(browser, server, add):
    add("Dune", authors="Frank Herbert", isbn13=DUNE, owner="Sam")
    second = add("Dune", authors="Frank Herbert", owner="Alex")
    # From the second copy's own page: that record is always offered, not the one that has the ISBN.
    pg = open_page(browser, f"{server}/#/scan?book={second['id']}")
    pg.fill("#isbnIn", DUNE)
    pg.press("#isbnIn", "Enter")
    sync_api.expect(pg.locator(f"[data-apply='{second['id']}']")).to_have_count(1)
    sync_api.expect(pg.locator("[data-refresh]")).to_have_count(0)
    # From the plain Scan tab: offered as "Also attach to Alex's copy".
    pg = open_page(browser, f"{server}/#/scan")
    pg.fill("#isbnIn", DUNE)
    pg.press("#isbnIn", "Enter")
    sync_api.expect(pg.locator(f"[data-apply='{second['id']}']")).to_contain_text("Alex")


def test_scan_review_lets_you_untick_a_field_to_keep_it(browser, server, add):
    from app import db

    book = add("Dune", authors="Frank Herbert", publisher="Old Press")
    pg = open_page(browser, f"{server}/#/scan")
    pg.fill("#isbnIn", DUNE)
    pg.press("#isbnIn", "Enter")
    pg.click(f"[data-apply='{book['id']}']")
    sync_api.expect(pg.locator(".chg")).to_have_count(3)   # ISBN, publisher, year
    pg.uncheck("input[data-field=publisher]")
    pg.click("#applyChecked")
    pg.wait_for_function("document.querySelector('#toast').textContent.includes('Updated')")
    saved = db.get_book(book["id"])
    assert saved["publisher"] == "Old Press" and saved["isbn13"] == DUNE


def test_add_form_second_autofill_replaces_the_first_and_flags_edition_fields(browser, server, lookups):
    first = {"title": "Dune", "authors": "Frank Herbert", "publisher": "Ace", "published_year": "2005",
             "isbn13": DUNE, "categories": ["Fiction"], "cover_url": "", "source": "stub"}
    second = {"title": "Dune Messiah", "authors": "Frank Herbert", "publisher": "", "published_year": "",
              "isbn13": "", "categories": ["Classics"], "cover_url": "", "source": "stub"}
    lookups.queries = [first, second]
    pg = open_page(browser, f"{server}/#/add")
    pg.fill("#lq", "dune")
    pg.click("#lgo")
    pg.click("[data-i='0']")
    assert pg.input_value("#f_publisher") == "Ace"
    sync_api.expect(pg.locator("#editionHint")).to_contain_text("may belong to another edition")
    pg.click("#lgo")
    pg.click("[data-i='1']")
    assert pg.input_value("#f_title") == "Dune Messiah"
    assert pg.input_value("#f_publisher") == "" and pg.input_value("#f_isbn13") == ""
    assert pg.input_value("#f_tags") == "classics"
    sync_api.expect(pg.locator("#editionHint")).to_have_text("")


def test_add_form_warns_about_a_different_edition(browser, server, add):
    add("Dune", authors="Frank Herbert", isbn13="9780345339683")
    pg = open_page(browser, f"{server}/#/add")
    messages = []
    pg.on("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    pg.fill("#f_title", "Dune")
    pg.fill("#f_authors", "Frank Herbert")
    pg.fill("#f_isbn13", DUNE)
    pg.click("text=Save book")
    pg.wait_for_timeout(500)
    assert messages and "different edition" in messages[0]


def test_back_on_a_directly_opened_book_goes_to_the_library(browser, server, add):
    book = add("Dune")
    pg = open_page(browser, f"{server}/#/book/{book['id']}")
    pg.click("#backLink")
    sync_api.expect(pg.locator("h1")).to_have_text("Library")
    assert pg.url.endswith("#/library")


def test_back_inside_the_app_returns_to_the_previous_screen(browser, server, add):
    book = add("Dune")
    pg = open_page(browser, f"{server}/#/add")
    sync_api.expect(pg.locator("h1")).to_have_text("Add a book")   # the app has booted and listens for hash changes
    pg.goto(f"{server}/#/book/{book['id']}")   # hash navigation inside the app
    pg.click("#backLink")
    sync_api.expect(pg.locator("h1")).to_have_text("Add a book")


def test_offline_search_shows_a_friendly_message(browser, server):
    pg = open_page(browser, server)
    pg.context.set_offline(True)
    pg.fill("#q", "dune")
    sync_api.expect(pg.locator("#results")).to_contain_text("offline")
    assert "Failed to fetch" not in pg.inner_text("#results")


def test_failed_library_request_shows_an_error_and_retry(browser, server, add):
    add("Dune")
    pg = open_page(browser, server)
    sync_api.expect(pg.locator("#q")).to_be_visible()   # booted, so the home view's own request is done
    pg.route("**/api/books?*", lambda r: r.abort())
    pg.goto(f"{server}/#/library")
    sync_api.expect(pg.locator("#retry")).to_be_visible()
    pg.unroute("**/api/books?*")
    pg.click("#retry")
    sync_api.expect(pg.locator(".grid .gt")).to_have_text("Dune")


def test_missing_camera_gets_a_friendly_message(browser, server):
    script = ("navigator.mediaDevices.getUserMedia = () => "
              "Promise.reject(new DOMException('Requested device not found', 'NotFoundError'));")
    pg = open_page(browser, f"{server}/#/scan", init_script=script)
    sync_api.expect(pg.locator("#scanResult")).to_contain_text("No camera was found")
    assert "Requested device" not in pg.inner_text("#scanResult")


def test_slow_home_view_cannot_overwrite_newer_search_results(browser, server, add):
    add("Dune")
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    pg = ctx.new_page()

    def slow(route):
        time.sleep(1.0)
        route.continue_()

    pg.route("**/api/books?sort=recent*", slow)
    pg.goto(server)                   # the empty-search home view starts loading (slowly)
    pg.fill("#q", "dune")
    sync_api.expect(pg.locator(".verdict.own")).to_be_visible()
    pg.wait_for_timeout(2500)         # the slow home response arrives late
    sync_api.expect(pg.locator(".verdict.own")).to_be_visible()


def test_shell_opens_offline_from_the_service_worker_cache(browser, server):
    url = server.replace("127.0.0.1", "localhost")
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    pg = ctx.new_page()
    pg.goto(url)
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    pg.reload()   # now controlled by the worker
    pg.wait_for_function("navigator.serviceWorker.controller !== null")
    keys = pg.evaluate("caches.keys().then(async (ks) => (await (await caches.open(ks[0])).keys()).length)")
    assert keys >= 20   # shell, modules, icons, manifest and ZXing were all precached
    ctx.set_offline(True)
    pg.reload()
    sync_api.expect(pg.locator("#q")).to_be_visible()   # the shell rendered with no network


PARITY_BOOKS = [
    ("Dune", "Frank Herbert", "9780441013593"),
    ("Harry Potter and the Goblet of Fire", "J.K. Rowling", ""),
    ("The Name of the Rose", "Umberto Eco", ""),
    ("Middlemarch", "George Eliot", ""),
    ("The Hobbit: Or There and Back Again", "J.R.R. Tolkien", ""),
    ("Dune Messiah", "Frank Herbert", ""),
]
PARITY_QUERIES = ["dune", "Dune Messiah", "the dune", "harry potter", "harry poter", "goblet of fire",
                  "name of the rose",
                  "name of the rise", "middlemarh", "eliot", "tolkien", "the hobbit", "hobbit there and back",
                  "0441013597", "978-0-441-01359-3", "zzzzz", "herbert", "dune frank herbert", "rose"]


def test_offline_matching_agrees_with_the_server_verdicts(browser, server, add):
    for title, authors, isbn in PARITY_BOOKS:
        add(title, authors=authors, isbn13=isbn)
    pg = open_page(browser, server)
    sync_api.expect(pg.locator("#q")).to_be_visible()
    got = pg.evaluate("""async (queries) => {
      const { searchSnapshot } = await import('/static/js/offline.js');
      const books = await (await fetch('/api/snapshot')).json();
      const out = {};
      for (const q of queries) {
        const r = searchSnapshot({ books, at: 0 }, q);
        out[q] = [r.verdict, r.owned.map((b) => b.id).sort(), r.similar.map((b) => b.id).sort()];
      }
      return out;
    }""", PARITY_QUERIES)
    from app import db

    for q in PARITY_QUERIES:
        s = db.search(q)
        want = [s["verdict"] if s["verdict"] != "mentioned" else "none",
                sorted(b["id"] for b in s["owned"]), sorted(b["id"] for b in s["similar"])]
        assert got[q] == want, q


def test_search_works_offline_from_the_saved_copy(browser, server, add):
    add("Dune", authors="Frank Herbert", isbn13="9780441013593")
    url = server.replace("127.0.0.1", "localhost")
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    pg = ctx.new_page()
    pg.goto(url)
    sync_api.expect(pg.locator("#q")).to_be_visible()
    pg.wait_for_function("indexedDB.databases().then((d) => d.some((x) => x.name === 'bookshelf'))")
    pg.wait_for_function("""new Promise((res) => { const r = indexedDB.open('bookshelf');
      r.onsuccess = () => { const t = r.result.objectStoreNames.contains('kv')
        ? r.result.transaction('kv').objectStore('kv').get('library') : null;
        if (!t) return res(false); t.onsuccess = () => res(!!t.result); }; })""")
    ctx.set_offline(True)
    pg.fill("#q", "dune")
    sync_api.expect(pg.locator(".verdict.own")).to_be_visible()
    sync_api.expect(pg.locator(".offlinebar")).to_contain_text("Offline, library as of")


def test_library_filters_live_in_the_hash_and_back_restores_them(browser, server, add):
    add("Dune", authors="Frank Herbert", owner="Me")
    b = add("Emma", authors="Jane Austen", owner="Spouse")
    pg = open_page(browser, f"{server}/#/library")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)
    pg.click("#ownerFilters button[data-owner='Spouse']")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(1)
    assert "owner=Spouse" in pg.url
    pg.click("#gridItems a")
    sync_api.expect(pg.locator("h1")).to_contain_text("Emma")
    assert f"/book/{b['id']}" in pg.url
    pg.go_back()
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(1)
    assert "owner=Spouse" in pg.url
    assert pg.get_attribute("#ownerFilters button[data-owner='Spouse']", "aria-pressed") == "true"


def test_library_back_restores_the_scroll_position(browser, server, add):
    for i in range(130):
        add(f"Book {i:03d}", authors="A Writer")
    pg = open_page(browser, f"{server}/#/library?sort=title")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(100)
    pg.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(130)   # the second page loaded
    pg.evaluate("window.scrollTo(0, document.body.scrollHeight - 1500)")
    y = pg.evaluate("window.scrollY")
    pg.evaluate("location.hash = document.querySelectorAll('#gridItems a')[129].getAttribute('href')")
    sync_api.expect(pg.locator("h1")).to_contain_text("Book 129")
    pg.go_back()
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(130)
    pg.wait_for_function(f"Math.abs(window.scrollY - {y}) < 40")


def test_filters_sheet_applies_format_and_view_toggle(browser, server, add):
    add("Dune", format="Hardcover")
    add("Emma", format="Paperback")
    pg = open_page(browser, f"{server}/#/library")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)
    pg.click("#openSheet")
    pg.select_option("#format", "Hardcover")
    pg.click("#closeSheet")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(1)
    assert "format=Hardcover" in pg.url
    pg.click("#viewBtn")   # grid -> list
    sync_api.expect(pg.locator("#gridItems.list")).to_be_visible()
    # Everything on the bar fits the 390 px screen: nothing scrolls sideways.
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for sel in ("#lq", "#openSheet", "#viewBtn"):
        assert pg.locator(sel).bounding_box()["x"] + pg.locator(sel).bounding_box()["width"] <= 390


def test_book_page_has_edit_on_top_overflow_menu_and_folded_description(browser, server, add):
    book = add("Dune", authors="Frank Herbert", description="A long story. " * 80)
    pg = open_page(browser, f"{server}/#/book/{book['id']}")
    sync_api.expect(pg.locator("h1")).to_have_text("Dune")
    assert pg.locator(".bookbar >> text=Edit").bounding_box()["y"] < 80   # Edit is at the top
    sync_api.expect(pg.locator("#moreMenu")).to_be_hidden()
    sync_api.expect(pg.locator("#del")).to_be_hidden()   # Delete is tucked away
    pg.click("#moreBtn")
    sync_api.expect(pg.locator("#del")).to_be_visible()
    assert pg.get_attribute("#moreBtn", "aria-expanded") == "true"
    pg.keyboard.press("Escape")
    sync_api.expect(pg.locator("#moreMenu")).to_be_hidden()
    folded = pg.evaluate("document.querySelector('#desc').clientHeight")
    pg.click("#descMore")
    assert pg.evaluate("document.querySelector('#desc').clientHeight") > folded * 2
    pg.once("dialog", lambda d: d.accept())
    pg.click("#moreBtn")
    pg.click("#del")
    sync_api.expect(pg.locator("h1")).to_have_text("Library")


def test_search_box_polish_and_accessibility(browser, server, add):
    add("Dune", authors="Frank Herbert")
    pg = open_page(browser, server)
    sync_api.expect(pg.locator("#q")).to_be_visible()
    assert pg.get_attribute("#q", "aria-label") == "Search your library"
    assert pg.get_attribute(".tabbar a.active", "aria-current") == "page"
    assert pg.locator(".tabbar a[aria-current]").count() == 1
    sync_api.expect(pg.locator(".scanin")).to_be_visible()
    # recent searches: remembered on Enter, shown when the box is empty, tappable
    pg.fill("#q", "dune")
    pg.press("#q", "Enter")
    pg.fill("#q", "")
    sync_api.expect(pg.locator("[data-recent='dune']")).to_be_visible()
    pg.click("[data-recent='dune']")
    sync_api.expect(pg.locator(".verdict.own")).to_be_visible()
    # touch targets and no emoji icons
    pg.goto(f"{server}/#/library")
    sync_api.expect(pg.locator("#ownerFilters button").first).to_be_visible()
    assert all(b["height"] >= 44 for b in pg.eval_on_selector_all(
        "#ownerFilters button", "els => els.map(e => e.getBoundingClientRect().toJSON())"))
    pg.goto(f"{server}/#/scan")
    sync_api.expect(pg.locator("#photoBtn")).to_be_visible()
    assert "📷" not in pg.inner_text("#photoBtn")


def test_theme_toggle_owner_colours_and_dark_launch(browser, server, add):
    add("Dune", owner="Me")
    add("Emma", owner="Spouse")
    pg = open_page(browser, f"{server}/#/library")
    sync_api.expect(pg.locator("#themeBtn")).to_have_text("Theme: system")
    bg = lambda: pg.evaluate("getComputedStyle(document.body).backgroundColor")  # noqa: E731
    pg.click("#themeBtn")   # system -> light
    assert pg.evaluate("document.documentElement.dataset.theme") == "light" and bg() == "rgb(247, 243, 238)"
    pg.click("#themeBtn")   # light -> dark
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark" and bg() == "rgb(23, 19, 15)"
    pg.reload()   # remembered, applied before first paint
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    pg.goto(f"{server}/#/library?view=list")
    sync_api.expect(pg.locator(".chip.owner")).to_have_count(2)
    hues = set(pg.eval_on_selector_all(".chip.owner", "els => els.map(e => e.style.getPropertyValue('--oh'))"))
    assert len(hues) == 2   # each owner has its own colour
    assert pg.locator("meta[name=theme-color]").count() == 2


def test_wide_screen_shows_list_and_book_side_by_side_and_slash_focuses_search(browser, server, add):
    add("Dune", authors="Frank Herbert")
    emma = add("Emma", authors="Jane Austen")
    ctx = browser.new_context(viewport={"width": 1200, "height": 800})
    pg = ctx.new_page()
    pg.goto(f"{server}/#/library?sort=title")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)
    pg.click(f"#gridItems a[href='#/book/{emma['id']}']")
    sync_api.expect(pg.locator("#detail h1")).to_have_text("Emma")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)   # the list stayed
    assert pg.evaluate("document.body.classList.contains('twopane')")
    sync_api.expect(pg.locator("#gridItems a.sel")).to_have_count(1)
    left, right = pg.locator("#view").bounding_box(), pg.locator("#detail").bounding_box()
    assert left["x"] + left["width"] <= right["x"]   # side by side
    pg.click("#gridItems a >> nth=0")
    sync_api.expect(pg.locator("#detail h1")).to_have_text("Dune")
    # "/" focuses search from anywhere that is not a text field
    pg.keyboard.press("/")
    sync_api.expect(pg.locator("#q")).to_be_focused()
    # narrow screens keep the single-pane flow
    pg.set_viewport_size({"width": 390, "height": 844})
    sync_api.expect(pg.locator("#detail")).to_be_hidden()



def test_stats_page_and_goal_card_render(browser, server, add):
    from datetime import date

    add("Dune", authors="Frank Herbert", read_at=f"{date.today().year}-01-02")
    pg = open_page(browser, f"{server}/#/stats")
    sync_api.expect(pg.locator("h1")).to_have_text("Stats")
    pg.fill("#goal", "5")
    pg.click("#goalForm button")
    sync_api.expect(pg.locator("[role=progressbar]").first).to_be_visible()
    pg.goto(f"{server}/#/")
    sync_api.expect(pg.locator(".goalcard")).to_contain_text("1 of 5")


def test_year_in_review_page_from_stats(browser, server, add):
    add("Long", authors="A One", read_at="2024-02-20", page_count=900)
    pg = open_page(browser, f"{server}/#/stats")
    sync_api.expect(pg.locator("a[href='#/year/2024']")).to_be_visible()
    pg.click("a[href='#/year/2024']")
    sync_api.expect(pg.locator("h1")).to_have_text("2024 in review")
    sync_api.expect(pg.locator("body")).to_contain_text("Longest book")


def test_wishlist_flow_from_search_to_bought_it(browser, server):
    pg = open_page(browser, server)
    pg.fill("#q", "Piranesi")
    sync_api.expect(pg.locator(".verdict.none")).to_be_visible()
    pg.click("[data-wish-add]")
    sync_api.expect(pg.locator("#toast")).to_contain_text("wishlist")
    pg.fill("#q", "")
    pg.fill("#q", "Piranesi")
    sync_api.expect(pg.locator(".verdict.maybe")).to_contain_text("On your wishlist")
    sync_api.expect(pg.locator(".verdict.own")).to_have_count(0)   # a wish is not "owned"
    pg.goto(f"{server}/#/wishlist")
    sync_api.expect(pg.locator("h1")).to_have_text("Wishlist")
    sync_api.expect(pg.locator("body")).to_contain_text("Piranesi")
    pg.click("[data-wish-buy]")
    sync_api.expect(pg.locator("h1")).to_have_text("Piranesi")
    pg.goto(f"{server}/#/wishlist")
    sync_api.expect(pg.locator("body")).to_contain_text("Nothing on the wishlist yet")


def test_lend_a_book_shows_on_home_and_return_it(browser, server, add):
    book = add("Dune", authors="Frank Herbert")
    pg = open_page(browser, f"{server}/#/book/{book['id']}")
    sync_api.expect(pg.locator("h1")).to_have_text("Dune")
    pg.click("#moreBtn")
    pg.click("#lendBtn")
    pg.fill("#borrower", "Sam")
    pg.click("#lendForm button[type=submit]")
    sync_api.expect(pg.locator(".loancard")).to_contain_text("Lent to Sam")
    pg.goto(f"{server}/#/")
    sync_api.expect(pg.locator("body")).to_contain_text("With Sam")
    pg.goto(f"{server}/#/book/{book['id']}")
    pg.click("#returnBtn")
    sync_api.expect(pg.locator(".loancard")).to_have_count(0)


def test_surprise_me_opens_an_unread_book(browser, server, add):
    add("Read one", read_at="2025-01-01")
    add("Unread one")
    pg = open_page(browser, f"{server}/#/library")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)
    pg.click("#surprise")
    sync_api.expect(pg.locator("h1")).to_have_text("Unread one")


def test_series_page_from_the_book_page(browser, server, add):
    book = add("Book 1", authors="Ann Author", series="Saga", series_number="1")
    add("Book 2", series="Saga", series_number="2")
    pg = open_page(browser, f"{server}/#/book/{book['id']}")
    sync_api.expect(pg.locator("h1")).to_have_text("Book 1")
    pg.click("a[href^='#/series/']")
    sync_api.expect(pg.locator("h1")).to_have_text("Saga")
    pg.fill("#total", "4")
    pg.click("#totalForm button")
    sync_api.expect(pg.locator(".card")).to_contain_text("You own 2 of 4")
    sync_api.expect(pg.locator(".card")).to_contain_text("Missing: #3, #4")
    pg.goto(f"{server}/#/book/{book['id']}")
    pg.click("a[href^='#/library?q=Ann']")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(1)


def test_scanner_torch_zoom_and_non_book_hint(browser, server):
    script = """
      const c = document.createElement('canvas'); c.width = 64; c.height = 48;
      const stream = c.captureStream(5);
      c.getContext('2d').fillRect(0, 0, 64, 48);
      const track = stream.getVideoTracks()[0];
      window.__applied = [];
      track.getCapabilities = () => ({ torch: true, zoom: { min: 1, max: 4, step: 0.1 } });
      track.applyConstraints = async (x) => { window.__applied.push(JSON.stringify(x)); };
      navigator.mediaDevices.getUserMedia = async () => stream;
      window.BarcodeDetector = class { static async getSupportedFormats() { return ['ean_13']; }
        async detect() { return [{ rawValue: '5012345678900' }]; } };
    """
    pg = open_page(browser, f"{server}/#/scan", init_script=script)
    sync_api.expect(pg.locator("#torchBtn")).to_be_visible()
    sync_api.expect(pg.locator("#camHint")).to_contain_text("is not a book")
    pg.click("#torchBtn")
    assert pg.get_attribute("#torchBtn", "aria-pressed") == "true"
    pg.fill("#zoomIn", "2")
    pg.wait_for_function("window.__applied.some((x) => x.includes('zoom'))")
    assert any('"torch":true' in x for x in pg.evaluate("window.__applied"))


def test_batch_scan_queue_review_and_save(browser, server, add, lookups):
    lookups.add("9780345339683", title="The Hobbit", authors="J.R.R. Tolkien", publisher="Del Rey")
    lookups.add("9780441013593", title="Dune", authors="Frank Herbert")
    add("Dune", authors="Frank Herbert")   # imported copy without an ISBN: the scan can update it
    script = """
      const c = document.createElement('canvas'); c.width = 64; c.height = 48;
      navigator.mediaDevices.getUserMedia = async () => {   // a fresh canvas and stream per call, like a real camera
        const cv = document.createElement('canvas'); cv.width = 64; cv.height = 48;
        const g = cv.getContext('2d'); let n = 0;
        setInterval(() => { g.fillStyle = n++ % 2 ? '#fff' : '#000'; g.fillRect(0, 0, 64, 48); }, 100);
        return cv.captureStream(10);
      };
      window.__codes = [];
      window.BarcodeDetector = class { static async getSupportedFormats() { return ['ean_13']; }
        async detect() { return window.__codes.map((rawValue) => ({ rawValue })); } };
    """
    pg = open_page(browser, f"{server}/#/scan", init_script=script)
    sync_api.expect(pg.locator("#batchToggle")).to_be_visible()
    pg.check("#batchToggle")
    pg.evaluate("window.__codes = ['9780345339683', '9780441013593']")
    sync_api.expect(pg.locator(".batchrow")).to_have_count(2)   # both joined the queue, camera still on
    sync_api.expect(pg.locator("#cam")).to_be_visible()
    sync_api.expect(pg.locator("#saveBatch")).to_have_text("Save 2 of 2")
    dune = pg.locator(".batchrow", has_text="Dune")
    assert dune.locator("select").input_value().startswith("update:")   # defaults to the book already owned
    pg.evaluate("window.__codes = []")
    pg.click("#saveBatch")
    sync_api.expect(pg.locator("#toast")).to_contain_text("1 added, 1 updated")
    pg.goto(f"{server}/#/library")
    sync_api.expect(pg.locator("#gridItems a")).to_have_count(2)   # Dune (updated, not duplicated) and The Hobbit


def test_home_warns_when_there_is_no_backup_and_shows_the_age_when_there_is(browser, server, add, tmp_path):
    add("Dune")
    pg = open_page(browser, server)
    sync_api.expect(pg.locator("[role=alert]")).to_contain_text("No backup yet")
    from app import backup

    backup.create_backup(tmp_path / "bk", keep=3)
    pg = open_page(browser, server)
    sync_api.expect(pg.locator("p.small.muted", has_text="Last backup today")).to_be_visible()
    assert pg.locator("[role=alert]").count() == 0


def test_no_screen_breaks_the_content_security_policy(browser, server, add):
    book = add("Dune", authors="Frank Herbert", cover_url="https://img.invalid/missing.jpg")
    pg = open_page(browser, server, bypass_csp=False, init_script="""
      window.__csp = [];
      document.addEventListener('securitypolicyviolation',
        (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));""")
    for route in ("#/", "#/library", f"#/book/{book['id']}", f"#/book/{book['id']}/edit", "#/stats", "#/wishlist",
                  "#/add", "#/scan"):
        pg.goto(f"{server}/{route}")
        pg.wait_for_timeout(400)
    pg.evaluate("import('/static/js/scanner.js').then(() => 0)")   # the module loads under the policy
    pg.goto(f"{server}/#/library?view=list")
    sync_api.expect(pg.locator(".item .placeholder")).to_be_visible()   # the broken cover fell back to its title
    # the ZXing fallback is a classic script: it must load and run under script-src 'self'
    pg.evaluate("new Promise((res, rej) => { const s = document.createElement('script');"
                " s.src = '/static/vendor/zxing.min.js'; s.onload = res; s.onerror = rej;"
                " document.head.appendChild(s); })")
    assert pg.evaluate("typeof ZXing") == "object"
    assert pg.evaluate("window.__csp") == []
    assert pg.js_errors == []
