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
