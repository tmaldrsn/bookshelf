# Bookshelf: Plan

> Source of truth for what to build next. Items come from the audit of 2026-11-28 at
> commit `d39c7e8`, reviewed by the owner on the Bookshelf Audit Board
> (https://claude.ai/artifact/TgboiRummYiPQHk8vCjiqG). Item IDs (B01, B02, ...) match the
> board. When you finish an item, change its `STATUS:` line in this file in the same commit.

## What the app is for

A phone-friendly home-library app for two people. The main job is answering "do we own
this book?" in a couple of seconds while standing in a shop, by typing or scanning a barcode.
Everything else (adding books, scanning to fill in editions, reading state) supports that.

## How it is built

| Part | Choice |
| --- | --- |
| Server | Python 3.13, FastAPI, run with `uv run bookshelf` on the owner's Windows laptop |
| Data | One SQLite file (`data/bookshelf.db`) with an FTS5 index, covers in `data/covers/` |
| Front end | Vanilla JS, hash routing, no build step, installable PWA (`app/static/`) |
| Barcode | Native `BarcodeDetector`, else bundled ZXing (`app/static/vendor/zxing.min.js`) for iPhone |
| Metadata | Google Books and Open Library, no keys required |
| Network | Bound to `127.0.0.1`, reached from phones only through Tailscale Serve (HTTPS) |
| Backups | `python -m app.backup`, daily scheduled task (`scripts/install-backup.ps1`) |

Main files: `app/main.py` (routes), `app/db.py` (storage, search, ISBN helpers, scan
matching), `app/lookup.py` (metadata and covers), `app/importer.py` (bulk import CLI),
`app/backup.py`, `app/static/app.js` (all UI), `app/static/sw.js`.

## Owner rules

These hold for every change unless the owner says otherwise.

1. **Tailnet only.** No login screen, never exposed with `tailscale funnel` or port
   forwarding. Nothing in the app is reachable from the public internet.
2. **No AI or paid services.** The AI shelf-photo scan and the Anthropic dependency were
   removed on purpose (`da46baa`). Do not add model calls or API keys that are required.
3. **No front-end build step.** Plain JS, CSS and HTML served as files. Native ES modules
   are fine (B62).
4. **Barcode data rules.** A scan is authoritative for edition fields (ISBN, publisher,
   year, pages, web cover) and only fills blanks elsewhere. Owner, tags, notes, edition
   details and a cover the user photographed are never changed by a scan.
5. **Edition-aware duplicates.** Same ISBN is the same edition. A different ISBN is a
   different edition the household also owns, not a duplicate.
6. **Shelf location is being phased out.** Leave the `location` column, its import and
   CSV export as they are, but do not build new location UI, filters or search on it.
7. **No identity system.** There are no per-user logins (B51 rejected). When something
   needs a person (who wants a wishlist book), pick from the owners list
   (`BOOKSHELF_OWNERS`).
8. **Schema changes** follow the existing pattern until B50 is decided: new tables go in
   `SCHEMA` with `CREATE TABLE IF NOT EXISTS`, new columns through the column check in
   `db.init()`. Never drop or rename a column. Every change must open an existing database
   without loss.

## Working agreements for agents

- Run the app with `uv run bookshelf` and check UI changes at phone width (about 390 px)
  in light and dark mode.
- B55 (tests) comes first. After it lands, every bug fix adds a test that fails without
  the fix, and `uv run pytest` must pass before you push.
- Keep commits to one item, or a few closely related items, and name the IDs in the
  message (`B05: derive ISBN pair from the edited field`).
- When an item is done, set `STATUS: Done (<short commit hash>)` here. If you build part
  of it, use `STATUS: Partly built` and say what is left.
- If an item turns out to be wrong or much bigger than its size, stop and ask instead of
  improvising scope. Do not build Maybe or Rejected items.
- Sizes: S is under half a day, M is one to two days, L is several days.

## Build order

Work top to bottom. Items in the same phase can run in parallel on separate branches,
except where a dependency is noted.

| Phase | Items | Why first |
| --- | --- | --- |
| 0. Foundations | B55 tests, B56 lint and CI, B62 split `app.js` | Tests guard the fixes; splitting `app.js` early avoids merge conflicts between agents |
| 1. Correct answers | B01, B03, B04, B05, B06, B07, B08, B09, B10, B11 | Wrong answers and data risks |
| 2. Store speed | B13, B14, B16, B12 | The in-shop experience; B12 builds on B14's service worker work |
| 3. Library and pages | B17, B18, B19, B21, B24, B25, B28, B27 | Everyday UI |
| 4. Features | B29, B31, B32, B33, B34, B35, B36, B40, B41, B42, B43, B48 | New abilities; B36 after B35 and B43 |
| 5. Upkeep | B53, B54, B57, B58, B59, B60, B61 | Can slot in anywhere; B57 pairs well with B08 |

## Approved work (audit 2026-11-28)

### A. Wrong answers and data risks

- **B01** (P1, S) **Search says "You own this" for a different book.** The typo
  fallback compares the whole query to whole titles at a 0.72 cutoff, so close but
  different titles count as owned: "Harry Potter and the Goblet of Fire" shows a green
  ✓ for *Chamber of Secrets*, and "The Name of the Rose" for *The Name of the Wind*.
  Weak prefix hits also count: "Dune" reports 2 matches, *Dune Messiah* and a book whose
  note mentions Dune, and the count stops at 25. Build: decide the verdict in this order.
  An ISBN match is "You own this". A main-title match (normalized, subtitle and edition
  suffix removed) at a much stricter similarity than today is "You own this". Anything
  else (typo matches, partial titles, author-only hits) is an amber "Did you mean…?" or
  "Related books", never green. Hits that come only from notes, publisher or edition text
  go in a separate "Also mentioned in" list. Show the real total when results are capped,
  and name the owner of the matching copy in the verdict. Owner note: "ISBN first, and
  then by title but at a much stricter level." The audit's queries (above) become
  regression tests. Where: `app/db.py:272-323`, `app/static/app.js:191-197`.
  STATUS: Done (a901072).
- **B03** (P1, S) **Library silently stops at 500 books.** The grid requests the default
  500 rows and the header counts what came back, so 2,000 books show as "500 books".
  Build: return the real total with each page (field or `X-Total-Count`), load more as
  you scroll, and show the true count. Where: `app/db.py:235`, `app/main.py:504-507`,
  `app/static/app.js:256-259`. STATUS: Done (d71a639).
- **B04** (P2, S) **A second copy of the same edition can't get its ISBN.** When two
  records are the same edition (one per owner), scanning after the first is updated shows
  only "You own this" for the first. `/api/isbn` returns the second as a candidate but the
  page hides candidates when an exact match exists. From the second book's page, Scan
  barcode offers "Refresh its details", which updates the other record. Build: under an
  exact match, offer "Also attach to Spouse's copy?" for candidates; in targeted mode
  (`#/scan?book=ID`) always offer the target book. Where: `app/static/app.js:708-712,
  758-770`. STATUS: Done (a20cb79).
- **B05** (P2, S) **Editing an ISBN keeps the old one.** Changing ISBN-13 keeps the
  previous ISBN-10, so the book still matches the old edition; clearing only ISBN-13
  regenerates it from the old ISBN-10, so an ISBN can't be removed; values like "123" are
  saved. Build: keep ISBN-10 and ISBN-13 as two separate fields. When only one of them
  changes, re-derive the other from it (or clear the other when it is cleared). When the
  user enters both and they do not belong to the same book, keep both and show a warning
  instead of silently overwriting either. Reject bad checksums with a clear message on
  create and update, and check as the user types. Owner note: "Maybe keep both ISBN-10
  and ISBN-13 in separate fields if they are separate." Where: `app/db.py:120-131,
  156-157`, `app/main.py` (create and update), `app/static/app.js` (form).
  STATUS: Done (d71a639).
- **B06** (P2, S) **A barcode refresh can overwrite good details with guesses.** When
  Google Books lacks a field, publisher comes from the first of an Open Library work's
  many publishers, year from the work's first publication, pages from the median of all
  editions, and `apply-isbn` overwrites the record's values with them. Build: fill
  edition fields only from Google Books or Open Library's exact-edition record
  (`/isbn/{isbn}.json`), never from the work-level search. Before applying a scan to an
  existing record, show what will change (old → new) and let the user untick fields to
  keep. Where: `app/lookup.py:69-87, 151-172`, `app/main.py:585-613`.
  STATUS: Done (a20cb79).
- **B07** (P2, S) **Camera can stay on after leaving the scanner.** If the user leaves
  the Scan page while the camera is still starting, the stop handler is attached later
  for a page that's gone and the camera keeps running. Nothing pauses it when the app is
  backgrounded. Build: a start token checked after each `await` so a late start stops
  itself; stop on `visibilitychange` to hidden, restart on return. Found by reading the
  code; confirm on a phone. Where: `app/static/app.js:546-618`. STATUS: Done (a20cb79). Not yet confirmed on a real phone.
- **B08** (P2, S) **Restore can lose recent changes.** The safety copy before restore is
  a plain file copy of a WAL database, then `-wal` and `-shm` are deleted, so changes not
  yet checkpointed are lost. No integrity check on backup or restore, and nothing stops
  a restore while the app runs. Build: take the safety copy with SQLite's backup API, run
  `PRAGMA integrity_check` on each snapshot before zipping and after restoring, and refuse
  to restore while the app's port is in use. Where: `app/backup.py:546-563`.
  STATUS: Done (132cbc7).
- **B09** (P3, S) **Small validation gaps.** Copies accepts 0 or negative (−3 was saved);
  finished dates can be in the future (2999 was saved); the tag filter treats `_` and `%`
  as wildcards (`to_read` matches `toxread`); the Added date is shown in UTC so evening
  additions show tomorrow; CSV export doesn't escape cells starting with `= + - @`.
  Also add a "rebuild search index" command. Where: `app/main.py:434-465, 626-636`,
  `app/db.py:252`. STATUS: Done (d71a639).
- **B10** (P3, S) **Add form: autofill mixes records and the duplicate check is weak.**
  Picking a second lookup result keeps fields from the first and merges tags. Title-search
  autofill fills ISBN, publisher and year that may belong to another edition. The
  duplicate warning compares exact lowercase titles, while the server has the
  edition-aware `find_existing()` the importer uses. Build: clear lookup-filled fields
  before filling; mark edition fields filled from a title search as "from search, may be
  another edition"; add an endpoint around `find_existing()` and use it for the warning
  ("you own a different edition"). Where: `app/static/app.js:446-462, 496, 505-511`,
  `app/db.py:336-370`. STATUS: Done (1da6f15).
- **B11** (P2, S) **Error states and small front-end bugs.** Clearing the search then
  typing fast lets the slower home view overwrite new results; a failed request on
  Library or Edit leaves a blank screen; offline shows the raw "Failed to fetch"; with no
  camera the Scan page shows the raw "Requested device not found"; the book page's Back
  link uses `history.back()`, which leaves the app when the page was opened directly.
  Build: one shared error and offline message style, stale-response guards, friendly
  camera errors (`NotFoundError`, `NotAllowedError`, insecure context), and Back that
  falls back to `#/library`. Where: `app/static/app.js:183-188, 209-225, 256-265, 296,
  518-520, 719-722`. STATUS: Done (57a7d28).

### B. Store speed and offline

- **B12** (P2, M) **Search works offline.** The service worker never caches library
  data, so search fails with no signal. Build: keep a compact copy of the library (id,
  title, subtitle, authors, ISBNs, owner, read state) in IndexedDB, refreshed in the
  background; when the network fails, search it in the browser with the same verdict
  rules as B01 and show "Offline, library as of 2:15 pm". Do not include location
  (owner rule 6). Depends on B01 for the verdict rules and B14 for the service worker.
  Where: `app/static/sw.js`, `app/static/app.js`. STATUS: Done (4928aa0). Book pages and covers still need a connection; notes are not searched offline.
- **B13** (P2, S) **Instant scan verdict and cached lookups.** A scan waits on three
  outbound lookups (10 s timeout each) before saying whether you own the book, even when
  the ISBN is already in the library. Build: answer from the library first (return the
  ownership result immediately, or split into two calls) and fetch details after; cache
  lookup results by ISBN in a new SQLite table with an expiry; reuse one HTTP client; back
  off when Google returns 429 (it did for an anonymous request during the audit). Where:
  `app/main.py:568-578`, `app/lookup.py:21-22, 151-172`. STATUS: Done (55cc2b0).
- **B14** (P2, S) **Faster loading on a weak connection.** The service worker is
  network-first with no timeout; the 336 KB ZXing file isn't cached, so the first iPhone
  scan downloads it in the shop; no gzip; no cache headers, so updates can arrive stale.
  Build: serve the shell from cache and refresh in the background; precache ZXing,
  icons and manifest; version the cache and show "New version, refresh"; add
  `GZipMiddleware`; long-lived `immutable` caching for `/covers` (file names are UUIDs)
  and `no-cache` for the shell files. Where: `app/static/sw.js`, `app/main.py:641-653`,
  `app/static/index.html`. STATUS: Done (23f414b).
- **B16** (P3, S) **Repeated work on every search miss and page.** When search has no
  FTS hit (the usual "not owned" case), the typo fallback reads every row and runs
  `difflib` in Python: 52 ms at 500 books, 190 ms at 2,000, on every keystroke.
  `/api/config` recounts all tags and owners on each page and each time the search box is
  cleared. Build: keep a title and author list in memory, refreshed after writes; use a
  faster matcher (for example `rapidfuzz`); cache config and invalidate on writes. Keep
  B01's stricter rules. Where: `app/db.py:304-323, 392-402`, `app/static/app.js:121, 210`.
  STATUS: Done (43f7167). Used difflib cheap bounds and an in-memory catalog rather than adding rapidfuzz.

### C. Library and book pages

- **B17** (P2, S) **Back returns to where you were in Library.** Every route scrolls to
  the top and Library filters live only in memory. Build: keep filters in the hash
  (`#/library?owner=Sam&sort=author`) and restore the scroll position on Back. Where:
  `app/static/app.js:9-14, 146-160`. STATUS: Done (7b3c1a7).
- **B18** (P2, S) **Sort authors by surname and ignore "The".** Author sort uses the first
  name (Aaron Zeller lists before Zack Adams) and title sort files *The Hobbit* under T.
  Build: sort by the first author's surname (handle "Tolkien, J.R.R." as well as
  "J.R.R. Tolkien"), skip leading The, A and An in title sort, and add a series sort
  (series, then number). Precompute sort keys in columns if needed. Where:
  `app/db.py:227-232`. STATUS: Done (a76e1fe).
- **B19** (P2, M) **Better Library filters.** On a phone the filter chips scroll off the
  right edge and hide "Needs ISBN". Build: a text filter inside Library, format and
  "needs cover" filters, and a list, grid or shelf view toggle, with the filters fitting
  on screen (one tidy row plus a filter sheet). No location filter (owner rule 6). Uses
  B03's paging. Where: `app/static/app.js:229-284`. STATUS: Done (7b3c1a7).
- **B21** (P2, S) **Clearer book page.** Five buttons stack at the bottom under a long
  description. Build: Edit at the top, cover photo actions in one menu, Delete in an
  overflow menu, description collapsed to a few lines with More. Where:
  `app/static/app.js:288-369`. STATUS: Done (cf37d41).
- **B24** (P3, S) **Search box polish.** On iPhone the box shows two clear buttons,
  Safari's and the app's ×. Build: hide the native one
  (`::-webkit-search-cancel-button`), keep recent searches, and put a scan button inside
  the field. Where: `app/static/app.js:166-207`, `app/static/styles.css:188-194`.
  STATUS: Done (104ebf1).
- **B25** (P3, S) **Accessibility pass.** Filter chips are 34 px tall (target 44 px) and
  don't announce their state; the current tab has no `aria-current`; the search box has
  no label; amber text on amber background is 4.4:1 (needs 4.5:1); emoji icons (📷 on
  Scan, 📚 and 📭 on empty pages) sit beside line icons. Build: fix each, `aria-pressed`
  on toggle chips, visible focus on buttons, SVG icons throughout, honour
  `prefers-reduced-motion`. Where: `app/static/styles.css`, `app/static/app.js`,
  `app/static/index.html`. STATUS: Done (104ebf1).
- **B27** (P3, M) **Two-pane layout on wide screens.** The app is capped at 760 px.
  Build: above about 900 px show the list and the selected book side by side; `/` focuses
  search on a keyboard. Where: `app/static/styles.css:133-137`, `app/static/app.js`.
  STATUS: Done (d579d60).
- **B28** (P3, S) **Visual polish.** A display typeface for titles (self-hosted, no
  external font requests needed offline), a raised center Scan tab, owner colors on
  chips, a `theme-color` per color scheme and a dark manifest background (no white flash
  on launch), a Light, Dark, System toggle, and a cover-to-page view transition when
  motion is allowed. Where: `app/static/index.html:6`, `app/static/manifest.webmanifest`,
  `app/static/styles.css`. STATUS: Done (2db2cb5). Display face is a system serif stack, not a self-hosted font: fetching a font file was not done.

### D. Features

- **B29** (P2, M) **Wishlist that shows up in the store.** "Not in your library" offers
  Add to wishlist. Searching or scanning a wished-for book says "On your wishlist (Sam
  wants this)"; buying it moves it into the library in one tap, keeping the details.
  A wish can name a format ("want the hardcover") so a scan of a book you own in another
  format says "Upgrade found". The person is picked from the owners list (owner rule 7).
  Include a **Share as text** button that copies the wishlist as a plain bulleted list
  (title, author, format wanted) ready to paste into a text message; no link to the app.
  That part comes from the owner's note on B47. New table per owner rule 8; wishes must
  not count as owned anywhere (search, stats, export). Where: new table in `app/db.py`,
  routes in `app/main.py`, `app/static/app.js`. STATUS: Done (ba74291).
- **B31** (P2, M) **Batch scan mode.** For shelving sessions: the camera stays open, each
  scan goes into a queue with a default owner, and the user reviews and saves the queue
  at the end (apply to an existing record, add as new, or skip). Where:
  `app/static/app.js:668-829`. STATUS: Done (d29bbe7).
- **B32** (P3, M) **Series and author pages.** Tapping an author or series shows
  everything owned by them. A series page shows "You own 3 of 7" with missing numbers
  where the total is known (by hand, or from Open Library when available), and a scan of a
  book in a series says "you own #1–#3, this is #4". Uses B18's author parsing.
  STATUS: Partly built (24a8ec4). Series totals are entered by hand; fetching them from Open Library is not built.
- **B33** (P3, S) **"What should I read next?"** A Surprise me button on Library that
  picks an unread book you own, filtered by tag, owner, length or format.
  STATUS: Done (24a8ec4).
- **B34** (P3, M) **Lending tracker.** Mark a book lent to a named person with a date,
  show lent books on the home screen and on the book page, mark returned, and flag loans
  older than a set number of weeks. New table per owner rule 8. STATUS: Done (c0d1cf8).
- **B35** (P3, M) **Stats and a yearly goal.** Books by owner, format, decade, author and
  tag; books and pages read per year (from `read_at`); a yearly reading goal with progress
  on the home screen. STATUS: Done (54695d2).
- **B36** (P3, M) **Year in review.** A page summarising a year: books read and added
  (bought, once B43 exists), top authors, longest book, pace. Build after B35 and B43.
  STATUS: Done (577a9af).
- **B40** (P3, S) **Scanner upgrades.** Torch and zoom where the camera supports them; a
  short sound on success (iPhones ignore vibration); a hint when a non-book barcode is
  seen (today nothing happens); decode photos with `BarcodeDetector` first where
  available. Where: `app/static/app.js:559-666`. STATUS: Done (7408a5f). Torch and zoom depend on the camera; iPhone Safari offers neither. Not yet tried on a real phone.
- **B41** (P3, S) **Home-screen shortcuts and sharing into the app.** Manifest
  `shortcuts` for Scan and Search; a `share_target` so sharing a bookstore page opens a
  search for its title; add `id`, `scope` and a maskable icon to the manifest. Where:
  `app/static/manifest.webmanifest`, `app/main.py`. STATUS: Done (2bd1ea4). Share target and shortcuts need the app installed to the home screen on Android; not yet tried on a phone.
- **B42** (P3, S) **"Do we own it?" for Siri Shortcuts.** `GET /api/owns?q=` (title or
  ISBN) returning a one-line plain-text answer using B01's verdict rules, plus a short
  README section on building the Shortcut. STATUS: Done (2bd1ea4). Shortcut steps are in the README; not yet built on a real iPhone.
- **B43** (P3, M) **Purchase and condition details.** Price, date and where bought, plus
  condition, signed and first printing as real fields that can be filtered on, instead of
  free text in edition notes. Shown on the book page and form, included in CSV export and
  import. New columns per owner rule 8. STATUS: Done (10a9292).
- **B48** (P3, L) **New releases by authors you own.** A weekly check of Open Library
  (and optionally Hardcover, only if it needs no required key) for new titles by authors
  with several books in the library, shown as suggestions that can be added to the
  wishlist (B29) or dismissed. Runs inside the app process when it is up; no extra
  service. STATUS: Done (f2d8a66). Open Library only; the optional Hardcover source was not added.

### E. Backend and data

- **B53** (P3, S) **Faster imports with enrichment.** Online lookups run one book at a
  time (the semaphore never overlaps), so 500 books take 10 to 15 minutes. Run lookups
  concurrently (4 at a time), then insert in file order; make the dry run detect
  duplicates within the same file so its counts match a real run. Where:
  `app/importer.py:395-443`. STATUS: Done (bb39910).
- **B54** (P3, S) **API tidy-up.** Pydantic response models and one error shape
  (`{detail, code}`); remove `POST /api/books/bulk` (unused by the UI and skips
  duplicate checks) or route it through the importer's rules; remove dead code
  (`importer.TEXT_FIELDS`, the unused semaphore); serve a real favicon instead of the
  HTML page at `/favicon.ico`. Where: `app/main.py:518-522`, `app/importer.py:305`.
  STATUS: Done (bb39910).

### F. Quality, operations and security

- **B55** (P2, M) **Automated tests.** None exist. Add pytest with a temporary data
  directory per test (`BOOKSHELF_DATA_DIR`) and stubbed lookups (no network in tests).
  Cover ISBN conversion and checksums, the search verdict (with B01's audit queries),
  `find_existing` and `match_for_scan`, the importer's duplicate rule, the `apply-isbn`
  field rules (owner rule 4), and a backup and restore round trip. Do this first.
  STATUS: Done (22beecb).
- **B56** (P3, S) **Lint and CI.** `ruff` configured in `pyproject.toml` with a dev
  dependency group; a GitHub Actions workflow running ruff and pytest on push; a
  Playwright smoke test (search, add, edit, typed-ISBN scan) using the preinstalled
  browser. STATUS: Done (96c9c2e).
- **B57** (P2, S) **See that backups are working.** Show "Last backup 2 days ago" in the
  app (home screen or a small status page) and warn after 3 days; record a failed backup
  so the app can say so. Merge the README's two Backup sections into one. Where:
  `app/backup.py`, `README.md`. STATUS: Done (5d1a67d).
- **B58** (P3, S) **Logs and a health check.** Autostart runs the app hidden and discards
  its output. Write a rotating log to `data/logs/` and add `/api/health` (database OK,
  last backup age, app version). Where: `app/main.py`, `scripts/install-autostart.ps1`.
  STATUS: Done (5d1a67d). The autostart script change (console log) is not yet tried on the real scheduled task.
- **B59** (P3, S) **Safer cover downloads.** The server downloads any `cover_url`,
  follows redirects and reads the whole body. Allow only `http(s)` to public addresses
  (check after each redirect), only image content types, and cap the size (about 10 MB).
  Where: `app/main.py:468-478`, `app/lookup.py:245-257`. STATUS: Done (c767b84). Addresses are checked before each request, not pinned, so a hostile DNS server could still change its answer in between.
- **B60** (P3, S) **Security headers.** Replace the inline `onerror` handler in
  `coverHTML()` with one delegated listener, then send a Content-Security-Policy,
  `X-Content-Type-Options: nosniff` and `Referrer-Policy`. Inline `style=""` attributes
  must move to CSS classes first. Where: `app/static/app.js:66-70`, `app/main.py`.
  STATUS: Partly built (1032f49). Script, connections and frames are locked down and inline handlers are gone; about 70 inline style attributes remain, so the policy allows them (`style-src-attr`).
- **B61** (P3, S) **Docs and config fixes.** `.env.example` suggests `0.0.0.0` while the
  README says keep `127.0.0.1`; `pyproject.toml` still says "Add your description here";
  record the bundled ZXing version and license (`app/static/vendor/VENDOR.md`); add
  `backup.py` to the README's layout list; a short API and data-model section.
  STATUS: Partly built (e1b4221). The bundled ZXing version could not be read from the file, so VENDOR.md records its checksum and asks for the version to be filled in.
- **B62** (P3, M) **Split `app.js` into modules.** 839 lines mixing router, API helpers,
  scanner, forms and views. Split into native ES modules (for example `api.js`,
  `router.js`, `scanner.js`, one file per view) loaded with `<script type="module">`, no
  build step, no behavior change. Update the service worker's precache list. Do this in
  phase 0 so later front-end items land in the new layout. STATUS: Done (a2c7f3c).

## Maybe (not scheduled)

Kept for a later review. Do not build these without the owner's go-ahead.

- **B02** Shelf location visible and editable. Owner: "shelf location is not important,
  may be phasing out soon."
- **B15** Cover thumbnails and a lighter library list payload.
- **B20** Select several books and edit them together. Owner: "owner, tags, and read
  state; hold off on location."
- **B22** Undo and Trash instead of a delete confirm. Owner: "lean towards a soft delete
  for recovery purposes."
- **B23** Readable generated placeholder covers.
- **B26** Crop or remove a cover photo.
- **B30** Reading status, ratings and dates for each person.
- **B37** Import page in the app, Goodreads/StoryGraph imports, full JSON export.
- **B38** Duplicate finder and merge.
- **B39** Bulk fill of missing covers and descriptions, more metadata sources.
- **B44** Named lists beyond tags.
- **B47** Read-only wishlist link. The copyable text list from the owner's note is in
  B29; a link stays Maybe.
- **B50** Versioned database migrations.
- **B63** Docker option.

## Rejected

- **B45** Shelf location hierarchy with QR labels. Owner: "wait on this; needs thought
  on the location feature."
- **B46** Shelf-photo import with a vision model (owner rule 2).
- **B49** Ebook and audiobook links.
- **B51** Identity from Tailscale headers or a person picker (owner rule 7).
- **B52** Change history log.

## Open questions

1. **Migrations (B50, Maybe).** B29, B34, B43 and B13 add tables or columns. The existing
   "create if missing" pattern (owner rule 8) is enough for these, but versioned
   migrations would be safer once there are several tables. Promote B50 now, or keep the
   pattern?
2. **Soft delete (B22, Maybe).** The owner leans towards soft delete. If approved, it
   should land before B31 batch scanning and B29 wishlist moves, which add more ways to
   remove records.
3. **Location phase-out.** When location is removed for good, should the column be
   dropped from the UI-less paths too (import, CSV export, backups), or kept as data?
