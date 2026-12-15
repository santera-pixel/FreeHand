"""An installed add-on reaches a real HTTP server: page assets, routes, workbench actions and the CSP."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from freehand import addons, server
from test_addons import make_source


def fetch(base, path, token=None, body=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers=headers, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


@pytest.fixture
def web(tmp_path, isolated_home, monkeypatch):
    assert addons.cli_main(["install", str(make_source(tmp_path))]) == 0
    monkeypatch.setattr(addons, "_registry", None)
    httpd, hub = server.make_server(tmp_path / "project")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", hub
    httpd.shutdown()
    httpd.server_close()
    monkeypatch.setattr(addons, "_registry", None)


def test_index_injects_addon_assets_and_csp(web):
    base, hub = web
    status, headers, body = fetch(base, "/")
    assert status == 200
    page = body.decode("utf-8")
    assert '<script src="/addons-api.js"></script>' in page
    assert '<script src="/addons/demo/panel.js"></script>' in page
    assert '<link rel="stylesheet" href="/addons/demo/panel.css">' in page
    csp = headers.get("Content-Security-Policy", "")
    assert "http://127.0.0.1:9123" in csp and "https://example.test" in csp


def test_addon_static_files_and_traversal(web):
    base, hub = web
    status, headers, body = fetch(base, "/addons/demo/panel.js", token=hub.token)
    assert status == 200 and body.startswith(b"// panel")
    assert "javascript" in headers.get("Content-Type", "")
    status, _, _ = fetch(base, "/addons/demo/../addon.json", token=hub.token)
    assert status == 404
    status, _, _ = fetch(base, "/addons/missing/panel.js", token=hub.token)
    assert status == 404


def test_addon_routes_and_workbench_action(web):
    base, hub = web
    status, _, body = fetch(base, "/api/addons/demo/ping/ana?x=1", token=hub.token)
    assert status == 200 and json.loads(body) == {"pong": "ana", "q": "1"}
    status, _, body = fetch(base, "/api/addons/demo/echo", token=hub.token, body={"a": 2})
    assert status == 200 and json.loads(body) == {"got": {"a": 2}}
    status, _, body = fetch(base, "/api/workbench/demo-act?v=7", token=hub.token)
    assert status == 200 and json.loads(body) == {"acted": "7"}
    status, _, _ = fetch(base, "/api/addons/demo/ping/ana")
    assert status in (401, 403)


def test_disabled_addon_disappears_from_the_page(web):
    base, hub = web
    assert addons.cli_main(["disable", "demo"]) == 0
    try:
        status, _, body = fetch(base, "/")
        assert status == 200 and b"/addons/demo/panel.js" not in body and b"/addons-api.js" not in body
        status, _, body = fetch(base, "/api/addons/demo/ping/ana", token=hub.token)
        assert status == 404
    finally:
        assert addons.cli_main(["enable", "demo"]) == 0
