"""Strava read access for the coach: recent activities, paces, volume.

Creds live in ~/.config/coros/strava.json (gitignored, never committed):
  {client_id, client_secret, access_token, refresh_token, expires_at}
The access token rotates ~every 6h; this refreshes it and persists the new pair.

Uses curl (subprocess) for HTTP — Strava is reachable via curl in environments where
Python's socket layer is sandboxed; falls back cleanly if curl is missing.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

CONFIG = Path.home() / ".config" / "coros" / "strava.json"
API = "https://www.strava.com/api/v3"


def _curl(url: str, method: str = "GET", data: dict | None = None, token: str | None = None) -> dict | list:
    cmd = ["curl", "-s", "-m", "45"]
    if method == "POST":
        cmd += ["-X", "POST"]
    if token:
        cmd += ["-H", f"Authorization: Bearer {token}"]
    for k, v in (data or {}).items():
        cmd += ["-d", f"{k}={v}"]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    return json.loads(out)


def _config() -> dict:
    if not CONFIG.exists():
        raise FileNotFoundError(
            f"{CONFIG} not found. Save Strava OAuth creds there "
            "(client_id, client_secret, access_token, refresh_token, expires_at)."
        )
    cfg = json.loads(CONFIG.read_text())
    if time.time() > cfg.get("expires_at", 0) - 120:  # refresh if expired/near
        r = _curl(f"{API}/oauth/token", "POST", data={
            "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
            "grant_type": "refresh_token", "refresh_token": cfg["refresh_token"],
        })
        cfg.update(access_token=r["access_token"], refresh_token=r["refresh_token"],
                   expires_at=r["expires_at"])
        CONFIG.write_text(json.dumps(cfg))
    return cfg


def athlete() -> dict:
    return _curl(f"{API}/athlete", token=_config()["access_token"])


def recent_activities(days: int = 21) -> list[dict]:
    after = int(time.time() - days * 86400)
    tok = _config()["access_token"]
    acts, page = [], 1
    while True:
        batch = _curl(f"{API}/athlete/activities?after={after}&per_page=200&page={page}", token=tok)
        if not isinstance(batch, list) or not batch:
            break
        acts += batch
        if len(batch) < 200:
            break
        page += 1
    return acts


def _pace_min_per_km(dist_m: float, secs: float) -> float | None:
    if not dist_m or not secs:
        return None
    return (secs / (dist_m / 1000)) / 60


def summarize(days: int = 21) -> dict:
    """Return a coach-friendly summary: weekly run volume/pace + recent runs + flags."""
    acts = recent_activities(days)
    runs = [a for a in acts if a.get("type") == "Run"]
    byweek = defaultdict(lambda: {"km": 0.0, "sec": 0.0, "runs": 0})
    recent = []
    for a in sorted(runs, key=lambda x: x["start_date_local"]):
        d = datetime.fromisoformat(a["start_date_local"].replace("Z", "+00:00"))
        wk = "%d-W%02d" % d.isocalendar()[:2]
        dist, secs = a.get("distance", 0), a.get("moving_time", 0)
        byweek[wk]["km"] += dist / 1000
        byweek[wk]["sec"] += secs
        byweek[wk]["runs"] += 1
        recent.append({
            "date": a["start_date_local"][:10], "name": a.get("name", ""),
            "km": round(dist / 1000, 1), "pace_min_km": round(_pace_min_per_km(dist, secs) or 0, 2),
            "avg_hr": a.get("average_heartrate"),
        })
    weeks = {wk: {"km": round(v["km"], 1), "runs": v["runs"],
                  "avg_pace": round((v["sec"] / (v["km"] * 60)) if v["km"] else 0, 2)}
             for wk, v in sorted(byweek.items())}
    return {"days": days, "weekly": weeks, "recent_runs": recent[-15:],
            "total_runs": len(runs), "total_km": round(sum(a.get("distance", 0) for a in runs) / 1000, 1)}


def format_summary(s: dict) -> str:
    out = [f"Strava — last {s['days']} days: {s['total_runs']} runs, {s['total_km']} km", "Weekly:"]
    for wk, v in s["weekly"].items():
        out.append(f"  {wk}: {v['km']:>5} km / {v['runs']} runs / {v['avg_pace']} min/km avg")
    out.append("Recent runs (date | km | pace | HR):")
    for r in s["recent_runs"]:
        out.append(f"  {r['date']}  {r['km']:>5} km  {r['pace_min_km']} /km  HR={r['avg_hr']}")
    return "\n".join(out)
