import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_service_worker_precaches_every_module():
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    cached = set(re.findall(r"'(/static/[^']+)'", sw))
    modules = {f"/static/js/{p.name}" for p in (STATIC / "js").glob("*.js")}
    assert modules <= cached, f"missing from sw.js SHELL: {sorted(modules - cached)}"
    assert "/static/app.js" in cached


def test_index_loads_app_as_a_module():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<script type="module" src="/static/app.js">' in html


def test_service_worker_precaches_zxing_icons_and_manifest():
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    for path in ("/static/vendor/zxing.min.js", "/static/icon-192.png", "/static/icon-512.png",
                 "/static/icon.svg", "/manifest.webmanifest", "/"):
        assert f"'{path}'" in sw
    for path in re.findall(r"'(/static/[^']+)'", sw):
        assert (STATIC / path.removeprefix("/static/")).exists(), path


def test_shell_files_are_revalidated_and_covers_are_immutable(client):
    from app.main import app

    # The covers folder is mounted when the app is imported, so write into the mounted directory.
    mount = next(r for r in app.routes if getattr(r, "path", "") == "/covers")
    (Path(mount.app.directory) / "abc.jpg").write_bytes(b"x")
    assert client.get("/static/styles.css").headers["cache-control"] == "no-cache"
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert "immutable" in client.get("/covers/abc.jpg").headers["cache-control"]
    assert "no-cache" not in client.get("/api/config").headers.get("cache-control", "")


def test_large_responses_are_gzipped(client):
    r = client.get("/static/styles.css", headers={"accept-encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip"


def test_native_search_clear_button_is_hidden_and_motion_is_respected():
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "::-webkit-search-cancel-button" in css
    assert "prefers-reduced-motion: reduce" in css


def test_manifest_launches_dark_and_theme_color_follows_the_scheme():
    import json

    manifest = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["background_color"] == "#17130f"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'media="(prefers-color-scheme: dark)"' in html and 'media="(prefers-color-scheme: light)"' in html


def test_manifest_has_shortcuts_share_target_id_scope_and_a_maskable_icon():
    import json

    m = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["id"] == "/" and m["scope"] == "/"
    assert {s["short_name"] for s in m["shortcuts"]} == {"Scan", "Search"}
    assert m["share_target"]["action"] == "/share"
    maskable = [i for i in m["icons"] if i.get("purpose") == "maskable"]
    assert maskable and (STATIC / maskable[0]["src"].removeprefix("/static/")).exists()


def test_security_headers_and_no_inline_script(client):
    r = client.get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("style-src-attr")[0]
    assert "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"
    assert client.get("/api/health").headers["x-content-type-options"] == "nosniff"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and " onclick=" not in html
    assert "onerror=" not in (STATIC / "js" / "ui.js").read_text(encoding="utf-8")


def test_docs_and_config_do_not_contradict_each_other():
    root = STATIC.parent.parent
    env = (root / ".env.example").read_text(encoding="utf-8")
    assert "BOOKSHELF_HOST=127.0.0.1" in env and "Use 0.0.0.0" not in env
    assert "Add your description here" not in (root / "pyproject.toml").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "app/backup.py" in readme and "## API and data model" in readme
    assert readme.count("\n## Backup") == 1   # one Backups section, not two
    assert "zxing" in (STATIC / "vendor" / "VENDOR.md").read_text(encoding="utf-8").lower()
