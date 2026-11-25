"""Polls Zendesk Talk "current queue activity" in a background thread.

GET https://{subdomain}.zendesk.com/api/v2/channels/voice/stats/current_queue_activity
Rate limit: 2,500 requests / 5 minutes for this endpoint (so 1 every 2 s is ~6% of it).

Authentication
  oauth  (default) OAuth client-credentials grant. Create a *Confidential* OAuth client in
         Admin Center > Apps and integrations > APIs > OAuth clients. The Pi swaps the client
         id + secret for a short-lived access token (POST /oauth/tokens) and renews it itself.
         Calls act as the admin who created the client; we only ask for the `read` scope.
  token  Legacy API token ({email}/token). Zendesk stopped issuing these on 27 Oct 2026 and
         switches all of them off on 30 Apr 2027 - only kept for existing setups.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

import requests

log = logging.getLogger(__name__)

ENDPOINT = "/api/v2/channels/voice/stats/current_queue_activity.json"
TOKEN_ENDPOINT = "/oauth/tokens"


@dataclass(frozen=True)
class QueueSnapshot:
    calls_waiting: int = 0
    callbacks_waiting: int = 0
    longest_wait_time: int = 0  # seconds
    average_wait_time: int = 0
    agents_online: int = 0
    fetched_at: float = 0.0  # time.monotonic()

    @classmethod
    def from_api(cls, data: dict, fetched_at: float) -> "QueueSnapshot":
        q = data.get("current_queue_activity", data)
        return cls(
            calls_waiting=int(q.get("calls_waiting") or 0),
            callbacks_waiting=int(q.get("callbacks_waiting") or 0),
            longest_wait_time=int(q.get("longest_wait_time") or 0),
            average_wait_time=int(q.get("average_wait_time") or 0),
            agents_online=int(q.get("agents_online") or 0),
            fetched_at=fetched_at,
        )


class AuthError(Exception):
    pass


class RateLimited(Exception):
    def __init__(self, wait: float):
        super().__init__(f"retry after {wait}s")
        self.wait = wait


class OAuthClientCredentials:
    """Gets and caches an access token; renews it shortly before expiry or after a 401."""

    def __init__(self, base_url: str, client_id: str, client_secret: str,
                 scope: str = "read", lifetime: int = 3600):
        self.url = base_url + TOKEN_ENDPOINT
        self.client_id = client_id
        self.client_secret = client_secret
        self.scope = scope
        self.lifetime = max(300, min(172800, int(lifetime)))  # Zendesk allows 300 s - 48 h
        self._token: str | None = None
        self._expires = 0.0

    def invalidate(self) -> None:
        self._token = None

    def header(self, session: requests.Session) -> dict:
        if not self._token or time.monotonic() > self._expires - 120:
            self._fetch(session)
        return {"Authorization": f"Bearer {self._token}"}

    def _fetch(self, session: requests.Session) -> None:
        r = session.post(
            self.url,
            json={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "scope": self.scope,
                "expires_in": self.lifetime,
            },
            timeout=15,
        )
        if r.status_code == 429:
            raise RateLimited(float(r.headers.get("Retry-After", 30)))
        if not r.ok:
            try:
                detail = r.json()
                detail = detail.get("error_description") or detail.get("error") or detail
            except ValueError:
                detail = r.text[:200]
            raise AuthError(f"OAuth token request failed (HTTP {r.status_code}): {detail}")
        body = r.json()
        self._token = body["access_token"]
        self._expires = time.monotonic() + float(body.get("expires_in") or self.lifetime)
        log.info("Got Zendesk access token (valid %ss)", body.get("expires_in"))


class ZendeskPoller:
    def __init__(self, cfg: dict):
        self.subdomain = cfg["subdomain"]
        base = f"https://{self.subdomain}.zendesk.com"
        self.url = base + ENDPOINT
        self.interval = max(1.0, float(cfg.get("poll_seconds", 2)))
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "get-e-traffic-lights/0.2"

        self.auth_mode = cfg.get("auth", "oauth")
        self.oauth: OAuthClientCredentials | None = None
        if self.auth_mode == "oauth":
            client_id = cfg.get("client_id", "")
            secret = cfg.get("client_secret") or os.environ.get(
                cfg.get("client_secret_env", "ZENDESK_CLIENT_SECRET"), "")
            if not client_id or not secret or "paste" in secret:
                raise SystemExit(
                    "Zendesk OAuth not set up: put zendesk.client_id in config.yaml and "
                    "ZENDESK_CLIENT_SECRET=... in /etc/traffic-lights/zendesk.env")
            self.oauth = OAuthClientCredentials(
                base, client_id, secret, cfg.get("scope", "read"), cfg.get("token_lifetime", 3600))
        elif self.auth_mode == "token":
            token = cfg.get("api_token") or os.environ.get(cfg.get("api_token_env", "ZENDESK_API_TOKEN"), "")
            if not token or not cfg.get("email"):
                raise SystemExit("Zendesk token auth needs zendesk.email and ZENDESK_API_TOKEN.")
            self.session.auth = (f"{cfg['email']}/token", token)
        else:
            raise SystemExit(f"Unknown zendesk.auth {self.auth_mode!r} (use oauth or token)")

        self._latest: QueueSnapshot | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="zendesk", daemon=True)
        self.last_error: str | None = None

    def get(self) -> requests.Response:
        """GET the queue endpoint with auth; renews the OAuth token once on a 401."""
        for attempt in (1, 2):
            headers = self.oauth.header(self.session) if self.oauth else {}
            r = self.session.get(self.url, headers=headers, timeout=10)
            if r.status_code == 401 and self.oauth and attempt == 1:
                self.oauth.invalidate()
                continue
            return r
        return r

    def fetch(self) -> QueueSnapshot:
        r = self.get()
        if r.status_code == 429:
            raise RateLimited(float(r.headers.get("Retry-After", 30)))
        r.raise_for_status()
        return QueueSnapshot.from_api(r.json(), time.monotonic())

    @property
    def latest(self) -> QueueSnapshot | None:
        with self._lock:
            return self._latest

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        backoff = self.interval
        while not self._stop.is_set():
            try:
                snap = self.fetch()
                with self._lock:
                    self._latest = snap
                if self.last_error:
                    log.info("Zendesk OK again")
                self.last_error = None
                backoff = self.interval
            except RateLimited as e:
                log.warning("Rate limited by Zendesk, waiting %.0fs", e.wait)
                backoff = e.wait
            except Exception as e:  # network, auth, JSON...
                msg = f"{type(e).__name__}: {e}"
                if msg != self.last_error:
                    log.error("Zendesk poll failed: %s", msg)
                self.last_error = msg
                backoff = min(60.0, backoff * 2)
            self._stop.wait(backoff)
