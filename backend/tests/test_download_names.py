"""An export downloaded by the browser, and the log, keep their file name in any script."""

import re
from urllib.parse import unquote

import pytest

from app.routes import api as routes_api
from tests.test_api import client  # noqa: F401  (a fixture)

MERGED = {"segments": [{"speaker": "A", "start": 0, "end": 1, "text": "hi"}]}


@pytest.mark.parametrize("fmt, ext", [("srt", "srt"), ("srt,csv", "zip")])
@pytest.mark.parametrize("name", ["Talk – part 1", "日本語の会議", "Интервью", "Olá", "50% \"a\" 'b'", "a\r\nX-Evil: 1"])
def test_a_download_carries_its_name_in_any_script(client, name, fmt, ext):  # noqa: F811
    r = client.post(f"/api/export?format={fmt}", json={"merged": MERGED, "filename": name})
    assert r.status_code == 200 and "x-evil" not in r.headers
    m = re.fullmatch(r"attachment; filename=\"[ -~]*\"; filename\*=UTF-8''(\S+)", r.headers["content-disposition"])
    assert m and unquote(m[1]) == f"{name}.{ext}"


def test_a_plain_name_is_sent_as_before(client):  # noqa: F811
    r = client.post("/api/export?format=srt", json={"merged": MERGED, "filename": "My cut (2)"})
    assert r.headers["content-disposition"] == 'attachment; filename="My cut (2).srt"'
    log = client.get("/api/log/download").headers["content-disposition"]
    assert re.fullmatch(r'attachment; filename="whispermerger-log-[\d_-]+\.txt"', log)


def test_the_log_download_builds_its_header_the_same_way(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(routes_api.time, "strftime", lambda *_: "日")
    r = client.get("/api/log/download")
    assert r.status_code == 200 and "filename*=UTF-8''whispermerger-log-%E6%97%A5.txt" in r.headers["content-disposition"]
