"""Load credentials and settings from a gitignored config.toml.

Search order:
  1. $COROS_CONFIG (explicit path)
  2. ./config.toml (project root)
  3. ~/.config/coros/config.toml

See config.example.toml for the schema. Secrets never go in chat or git.
"""

from __future__ import annotations

import hashlib
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

_SEARCH = [
    Path("config.toml"),
    Path.home() / ".config" / "coros" / "config.toml",
]


@dataclass
class Config:
    email: str
    password_md5: str
    user_id: str = ""
    plan_name: str = "Training"
    hr_zones: dict = field(default_factory=dict)
    source_path: Path | None = None


def _config_path() -> Path:
    env = os.environ.get("COROS_CONFIG")
    if env:
        return Path(env)
    for p in _SEARCH:
        if p.exists():
            return p
    raise FileNotFoundError(
        "No config.toml found. Copy config.example.toml to config.toml and fill "
        "in your Coros email/password (see README)."
    )


def load_config() -> Config:
    path = _config_path()
    with path.open("rb") as f:
        data = tomllib.load(f)
    c = data.get("coros", {})
    email = c.get("email")
    if not email:
        raise ValueError(f"{path}: [coros].email is required")

    pw_md5 = c.get("password_md5")
    if not pw_md5:
        pw = c.get("password")
        if not pw:
            raise ValueError(
                f"{path}: set either [coros].password or [coros].password_md5"
            )
        pw_md5 = hashlib.md5(pw.encode()).hexdigest()

    zones = {int(k): tuple(v) for k, v in data.get("hr_zones", {}).items()}
    return Config(
        email=email,
        password_md5=pw_md5,
        user_id=str(c.get("user_id", "")),
        plan_name=c.get("plan_name", "Training"),
        hr_zones=zones,
        source_path=path,
    )
