"""Thin HTTP transport for the Coros Teams native API.

This is the ONLY module that changes if the pure-Python auth path turns out to be
blocked (e.g. request signing): everything above it (workout model, plan push
loop) is transport-agnostic. See docs/coros-native-push-confirmed.md.

Auth recap:
  - Login with MD5(password) -> accessToken.
  - Authenticated calls carry headers `accessToken` and
    `YFHeader: {"userId": <id>}`. No signing/nonce was found in the bundle notes.
  - Login 403s from datacenter IPs; run from a residential connection.
"""

from __future__ import annotations

import json
from pathlib import Path

import requests

API_BASE = "https://teamapi.coros.com"

# CONFIRMED 2026-05-30 (probe with throwaway creds): teamapi.coros.com/account/login
# returns 200 + accessToken for valid creds, 200 result=1030 for bad creds. No CSRF
# or signing required, and a residential IP is not blocked. The t.coros.com/api/login
# UI endpoint demands a CSRF token (unusable headless) and is intentionally omitted.
LOGIN_CANDIDATES = [
    ("https://teamapi.coros.com", "/account/login"),
]

# Coros result codes seen during login.
_OK_RESULTS = ("0000", "0")
_BAD_CREDENTIAL_RESULTS = {"1030"}

_TOKEN_CACHE = Path.home() / ".cache" / "coros" / "token.json"


class CorosError(RuntimeError):
    """A non-OK Coros API result (result != '0000') or transport failure."""


class CorosClient:
    def __init__(self, *, base_url: str = API_BASE, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json;charset=UTF-8",
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://t.coros.com",
                "Referer": "https://t.coros.com/",
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                ),
            }
        )
        self.access_token: str | None = None
        self.user_id: str | None = None

    # --- auth ---------------------------------------------------------------

    def _set_auth(self, token: str, user_id: str) -> None:
        self.access_token = token
        self.user_id = str(user_id)
        self.session.headers["accessToken"] = token
        self.session.headers["YFHeader"] = json.dumps({"userId": self.user_id})

    def login(self, email: str, password_md5: str, user_id: str = "") -> dict:
        """Authenticate. Tries known login endpoints; returns the response data.

        Raises CorosError with all attempts on total failure.
        """
        attempts: list[str] = []
        for host, path in LOGIN_CANDIDATES:
            url = host + path
            payload = {"account": email, "accountType": 2, "pwd": password_md5}
            try:
                r = self.session.post(url, json=payload, timeout=self.timeout)
            except requests.RequestException as e:
                attempts.append(f"{url} -> transport error: {e}")
                continue
            try:
                data = r.json()
            except ValueError:
                attempts.append(f"{url} -> HTTP {r.status_code}: {r.text[:200]}")
                continue
            result = str(data.get("result", ""))
            if result in _BAD_CREDENTIAL_RESULTS:
                raise CorosError(
                    f"Coros rejected your credentials: {data.get('message')!r}. "
                    "Check [coros].email / password in config.toml."
                )
            token = _dig(data, "accessToken")
            if r.status_code == 200 and token:
                uid = user_id or _dig(data, "userId") or _dig(data, "id") or ""
                self._set_auth(token, uid)
                self._save_cache()
                return data
            attempts.append(
                f"{url} -> HTTP {r.status_code} result={result} "
                f"msg={data.get('message')!r}"
            )
        raise CorosError("Login failed:\n  " + "\n  ".join(attempts))

    def use_cached(self) -> bool:
        if not _TOKEN_CACHE.exists():
            return False
        data = json.loads(_TOKEN_CACHE.read_text())
        if data.get("accessToken") and data.get("userId"):
            self._set_auth(data["accessToken"], data["userId"])
            return True
        return False

    def _save_cache(self) -> None:
        _TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        _TOKEN_CACHE.write_text(
            json.dumps({"accessToken": self.access_token, "userId": self.user_id})
        )

    # --- low-level ----------------------------------------------------------

    def _request(self, method: str, path: str, **kw) -> dict:
        url = self.base_url + path
        r = self.session.request(method, url, timeout=self.timeout, **kw)
        r.raise_for_status()
        data = r.json()
        result = str(data.get("result", data.get("code", "")))
        if result and result not in ("0000", "0"):
            raise CorosError(
                f"{method} {path} -> result={result} "
                f"message={data.get('message')!r}"
            )
        return data

    # --- training endpoints -------------------------------------------------

    def plan_query(self) -> dict:
        """List saved/library plans (note: does NOT include the active schedule
        plan; use schedule_query for that)."""
        return self._request("POST", "/training/plan/query", json={})

    def plan_detail(self, plan_id: str) -> dict:
        return self._request("GET", f"/training/plan/detail?id={plan_id}")

    def schedule_update(self, payload: dict) -> dict:
        return self._request("POST", "/training/schedule/update", json=payload)

    def schedule_query(self, start_day: int, end_day: int) -> dict:
        """Return the active in-schedule plan overlapping [start_day, end_day].

        CONFIRMED: this is a GET with params `startDate`/`endDate` (camelCase
        Date, NOT startDay) — the Day variant returns "Service exceptions". The
        response `data` is the active plan object (id, maxIdInPlan, pbVersion,
        entities, programs, ...).
        """
        return self._request(
            "GET",
            "/training/schedule/query",
            params={"startDate": start_day, "endDate": end_day},
        )

    def active_plan(self, around_day: int) -> dict:
        """Discover the active plan + its push context via schedule_query.

        schedule_query rejects wide ranges ("The date is out of range"), so this
        queries a ~90-day window centred on `around_day`. Returns the plan
        `data` dict (empty if no plan overlaps the window).
        """
        from datetime import datetime, timedelta

        d = datetime.strptime(str(around_day), "%Y%m%d").date()
        start = int((d - timedelta(days=45)).strftime("%Y%m%d"))
        end = int((d + timedelta(days=45)).strftime("%Y%m%d"))
        return self.schedule_query(start, end).get("data", {})


def _dig(obj, key):
    """Find `key` anywhere in a nested dict/list (login responses vary)."""
    if isinstance(obj, dict):
        if key in obj and obj[key]:
            return obj[key]
        for v in obj.values():
            found = _dig(v, key)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _dig(v, key)
            if found:
                return found
    return None
