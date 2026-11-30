"""How the actions tell a stopped server from a running one, on real sockets: nothing on the port is
noticed within about half a second (Windows takes 2 s to refuse a local connection), and that limit
is on making the connection only, so a server that is up but slow to answer still reads as up."""

import http.server
import json
import socket
import threading
import time

import pytest

from tests.test_actions import actions, cli


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def port(monkeypatch):
    p = _free_port()
    monkeypatch.setattr(actions, "PORT", p)
    monkeypatch.setattr(actions, "BASE", f"http://127.0.0.1:{p}")
    return p


def test_nothing_on_the_port_is_noticed_within_about_half_a_second(port, capsys):
    t = time.monotonic()
    assert actions._up() is False
    assert actions.status() == {"running": False, "url": actions.BASE}
    assert time.monotonic() - t < 1.6                      # two checks; each was 2 s before
    assert cli.main(["--json", "status"]) == 0             # scripts read a stopped server as an answer
    assert json.loads(capsys.readouterr().out) == {"running": False, "url": actions.BASE}


def test_a_server_slow_to_answer_is_still_up(port):
    class Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(1.0)                                 # longer than the connection limit
            body = b'{"entries": 0, "bytes": 0}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        t = time.monotonic()
        assert actions._up() is True
        assert time.monotonic() - t >= 1.0
    finally:
        server.shutdown()
        server.server_close()
