"""Set 8: the page uses /api/v2 only, never puts server text into HTML, and serves its own Chart.js."""
import hashlib
import os
import re

import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")
APP_JS = open(os.path.join(STATIC, "app.js"), encoding="utf-8").read()
INDEX = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
CHART_SHA256 = "aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8"


def _code(js: str) -> str:
    """The script without comments, so a comment that mentions innerHTML doesn't count."""
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"(?m)//.*$", "", js)


def test_app_js_never_assigns_to_innerhtml():
    code = _code(APP_JS)
    # Any assignment (=, +=) to innerHTML or outerHTML fails, even of a literal: the page builds DOM nodes.
    assert not re.search(r"\.(inner|outer)HTML\s*\+?=", code)


def test_app_js_has_no_other_html_or_code_sinks():
    code = _code(APP_JS)
    for sink in ("insertAdjacentHTML", "document.write", "eval(", "new Function", "createContextualFragment"):
        assert sink not in code, sink


def test_innerhtml_check_catches_a_variable():
    bad = 'entry.innerHTML = `<p>${a.answer}</p>`;\nnode.innerHTML += data.detail;'
    assert len(re.findall(r"\.(inner|outer)HTML\s*\+?=", _code(bad))) == 2


def test_page_calls_only_api_v2():
    calls = re.findall(r"""["'`](/api/[^"'`$]*)""", APP_JS)
    assert calls and all(c.startswith("/api/v2/") for c in calls), calls


def test_chart_js_is_vendored_and_pinned():
    path = os.path.join(STATIC, "vendor", "chart.umd.min.js")
    assert hashlib.sha256(open(path, "rb").read()).hexdigest() == CHART_SHA256
    scripts = re.findall(r'<script[^>]*src="([^"]+)"', INDEX)
    assert scripts == ["/static/vendor/chart.umd.min.js", "/static/app.js"]


def test_v1_routes_are_gone(client):
    assert client.post("/api/upload").status_code in (404, 405)
    assert client.post("/api/sample").status_code in (404, 405)
    assert client.post("/api/ask", json={}).status_code in (404, 405)
    paths = {getattr(r, "path", "") for r in main.app.routes}
    assert not {"/api/upload", "/api/sample", "/api/ask"} & paths
