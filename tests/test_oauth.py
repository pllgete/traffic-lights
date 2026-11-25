"""OAuth client-credentials flow against a tiny fake Zendesk."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from traffic_lights.zendesk import AuthError, ZendeskPoller


class FakeZendesk(BaseHTTPRequestHandler):
    tokens_issued = 0
    valid = set()
    token_requests = []

    def log_message(self, *a):
        pass

    def _json(self, code, body):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeZendesk.token_requests.append(body)
        if body.get("client_secret") != "s3cret" or body.get("grant_type") != "client_credentials":
            return self._json(401, {"error": "invalid_client", "error_description": "bad secret"})
        FakeZendesk.tokens_issued += 1
        tok = f"tok{FakeZendesk.tokens_issued}"
        FakeZendesk.valid.add(tok)
        self._json(200, {"access_token": tok, "token_type": "bearer", "expires_in": 1800, "scope": "read"})

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in FakeZendesk.valid:
            return self._json(401, {"error": "invalid_token"})
        self._json(200, {"current_queue_activity": {"calls_waiting": 2, "longest_wait_time": 12, "agents_online": 3}})


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    srv = HTTPServer(("127.0.0.1", 0), FakeZendesk)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeZendesk.tokens_issued, FakeZendesk.valid, FakeZendesk.token_requests = 0, set(), []
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def poller(base, secret="s3cret"):
    p = ZendeskPoller({"subdomain": "x", "client_id": "manila-traffic-lights", "client_secret": secret})
    p.url = base + "/api/v2/channels/voice/stats/current_queue_activity.json"
    p.oauth.url = base + "/oauth/tokens"
    return p


def test_token_fetched_once_and_reused(fake):
    p = poller(fake)
    s1, s2 = p.fetch(), p.fetch()
    assert (s1.calls_waiting, s1.longest_wait_time, s1.agents_online) == (2, 12, 3)
    assert FakeZendesk.tokens_issued == 1
    req = FakeZendesk.token_requests[0]
    assert req["scope"] == "read" and req["client_id"] == "manila-traffic-lights" and req["expires_in"] == 3600


def test_renews_after_401(fake):
    p = poller(fake)
    p.fetch()
    FakeZendesk.valid.clear()  # Zendesk revoked / expired the token
    assert p.fetch().calls_waiting == 2
    assert FakeZendesk.tokens_issued == 2


def test_bad_secret_gives_clear_error(fake):
    with pytest.raises(AuthError, match="bad secret"):
        poller(fake, secret="wrong").fetch()


def test_missing_oauth_config_exits():
    with pytest.raises(SystemExit, match="client_id"):
        ZendeskPoller({"subdomain": "x"})
