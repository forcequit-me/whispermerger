"""Only WhisperMerger's own page and programs on this machine can use the server: a website open in the
browser is refused, whether it asks from its own address (Origin) or points a name of its own at
127.0.0.1 (Host)."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

PAGE = "http://localhost:8756"


@pytest.fixture(scope="module")
def app():
    return create_app()


def _ask(app, method="GET", url="/api/cache/stats", base=PAGE, **headers):
    # The address as the Host a client sends: TestClient itself can't take [::1] in one
    return TestClient(app).request(method, url, headers={"Host": base.removeprefix("http://"), **headers})


@pytest.mark.parametrize("base", ["http://localhost:8756", "http://127.0.0.1:8811", "http://[::1]:8756",
                                  "http://LOCALHOST:8756", "http://localhost"])
def test_the_page_and_programs_on_this_machine_are_answered(app, base):
    assert _ask(app, base=base).status_code == 200                                    # CLI, MCP, curl: no Origin
    assert _ask(app, "POST", "/api/cache/clear", base, Origin=base).status_code == 200    # the page's own requests
    assert _ask(app, url="/", base=base).status_code == 200


@pytest.mark.parametrize("origin", ["https://example.com", "http://example.com:8756", "null", "https://localhost:8756",
                                    "http://localhost:3000", "http://localhost.example.com:8756", "file://"])
def test_another_website_is_refused(app, origin):
    for method, url in (("GET", "/api/cache/stats"), ("POST", "/api/cache/clear"), ("POST", "/api/shutdown"), ("GET", "/")):
        r = _ask(app, method, url, Origin=origin)
        assert r.status_code == 403, (method, url)
        assert "access-control-allow-origin" not in r.headers
    assert not app.state.stopping                                                     # the shutdown never ran


def test_a_browser_asking_first_gets_no_permission(app):
    r = _ask(app, "OPTIONS", "/api/export-to-folder", Origin="https://example.com",
             **{"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    assert r.status_code == 403 and not [h for h in r.headers if h.startswith("access-control")]


@pytest.mark.parametrize("host", ["example.com", "example.com:8756", "localhost.example.com:8756",
                                  "127.0.0.1.example.com", "192.168.1.20:8756", ""])
def test_another_name_for_this_machine_is_refused(app, host):
    assert _ask(app, Host=host).status_code == 403
    assert _ask(app, Host=host, Origin=f"http://{host}").status_code == 403           # "its own page", under that name
