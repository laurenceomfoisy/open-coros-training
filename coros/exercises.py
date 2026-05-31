"""Strength-exercise catalog lookup for gym workouts.

The Coros strength catalog (sportType 4) is bundled as templates/strength_catalog.json
(snapshotted from /training/exercise/query — the ids are stable Coros constants), so
gym workouts resolve exercise names offline and in tests. Each entry:
  {id, name (T-code), key (e.g. "push_ups"), overview, targetType, targetValue, sets}
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_CATALOG_PATH = Path(__file__).parent / "templates" / "strength_catalog.json"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower().strip()).strip("_")


def load_catalog() -> list[dict]:
    return json.loads(_CATALOG_PATH.read_text())


_BY_KEY: dict[str, dict] = {}


def _index() -> dict[str, dict]:
    if not _BY_KEY:
        for e in load_catalog():
            if e.get("key"):
                _BY_KEY[e["key"]] = e
    return _BY_KEY


def resolve_exercise(name: str) -> dict:
    """Resolve a user-supplied exercise name to a catalog entry.

    Tries exact normalized match, then substring match. Raises ValueError with a
    hint if nothing matches.
    """
    idx = _index()
    key = _norm(name)
    # exact, then singular/plural variants (plank -> planks, squat -> squats)
    for cand in (key, key + "s", key.rstrip("s")):
        if cand in idx:
            return idx[cand]
    matches = [e for k, e in idx.items() if key in k or k in key]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        opts = ", ".join(sorted(m["key"] for m in matches)[:8])
        raise ValueError(f"ambiguous gym exercise {name!r}; did you mean: {opts}")
    raise ValueError(
        f"unknown gym exercise {name!r}. Run `coros exercises {key.split('_')[0]}` "
        "to search the catalog."
    )


def search(term: str) -> list[dict]:
    t = _norm(term)
    return [e for e in load_catalog() if t in (e.get("key") or "")]
