"""Unit conversions for Coros workout targets.

Coros native API quirks (reverse-engineered, see docs/):
- Pace targets use intensityType=3 with intensityValue / intensityValueExtend in
  milliseconds-per-kilometre (sec/km * 1000). intensityValue is the FAST bound,
  intensityValueExtend is the SLOW bound.
- HR targets use intensityType=2. Either explicit bpm (isIntensityPercent=false,
  intensityValue/Extend = bpm) or percent-of-threshold (isIntensityPercent=true,
  intensityPercent/Extend = percent * 1000).
- Distance is carried internally in centimetres (1 km == 100000 units), e.g. the
  captured template's "302644" == 3.03 km.
- Step targets in the captured template are time-based: targetType=2, targetValue in
  whole seconds.
"""

from __future__ import annotations

import re

# --- pace -------------------------------------------------------------------

_PACE_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


def pace_to_sec_per_km(text: str) -> int:
    """'5:50' -> 350 (seconds per km)."""
    m = _PACE_RE.match(text)
    if not m:
        raise ValueError(f"bad pace {text!r}; expected M:SS like '5:50'")
    minutes, seconds = int(m.group(1)), int(m.group(2))
    if seconds >= 60:
        raise ValueError(f"bad pace {text!r}; seconds must be < 60")
    return minutes * 60 + seconds


def pace_to_ms_per_km(text: str) -> int:
    """'5:50' -> 350000 (ms per km, the unit Coros intensityValue uses)."""
    return pace_to_sec_per_km(text) * 1000


def parse_pace_range(text: str) -> tuple[int, int]:
    """'5:00-5:10' -> (fast_ms, slow_ms) = (300000, 310000).

    The faster (smaller sec/km) bound becomes intensityValue, the slower bound
    becomes intensityValueExtend, regardless of the order written.
    """
    parts = [p for p in re.split(r"[-–]", text) if p.strip()]
    if len(parts) == 1:
        v = pace_to_ms_per_km(parts[0])
        return v, v
    if len(parts) != 2:
        raise ValueError(f"bad pace range {text!r}; expected 'M:SS-M:SS'")
    a, b = pace_to_ms_per_km(parts[0]), pace_to_ms_per_km(parts[1])
    return (a, b) if a <= b else (b, a)


def sec_per_km_to_pace(sec: int) -> str:
    """350 -> '5:50' (for display)."""
    return f"{sec // 60}:{sec % 60:02d}"


# --- distance / time --------------------------------------------------------

_DIST_RE = re.compile(r"^\s*([\d.]+)\s*(km|m|mi)?\s*$", re.IGNORECASE)
_TIME_RE = re.compile(r"^\s*([\d.]+)\s*(min|m|s|sec|h|hr)?\s*$", re.IGNORECASE)

CM_PER_KM = 100000  # Coros internal distance unit: 1 km == 100000 (centimetres)


def parse_distance_m(text: str | float | int) -> float:
    """'8km' -> 8000.0 metres. '500m' -> 500.0. '5mi' -> 8046.7."""
    if isinstance(text, (int, float)):
        return float(text) * 1000  # bare number means km
    m = _DIST_RE.match(text)
    if not m:
        raise ValueError(f"bad distance {text!r}; expected like '8km' or '500m'")
    val = float(m.group(1))
    unit = (m.group(2) or "km").lower()
    if unit == "km":
        return val * 1000
    if unit == "m":
        return val
    if unit == "mi":
        return val * 1609.344
    raise ValueError(f"bad distance unit in {text!r}")


def parse_duration_s(text: str | int | float) -> int:
    """'45min' -> 2700. '10min' -> 600. '90s' -> 90. '1h' -> 3600."""
    if isinstance(text, (int, float)):
        return int(text) * 60  # bare number means minutes
    m = _TIME_RE.match(text)
    if not m:
        raise ValueError(f"bad duration {text!r}; expected like '45min' or '90s'")
    val = float(m.group(1))
    unit = (m.group(2) or "min").lower()
    if unit in ("min", "m"):
        return int(round(val * 60))
    if unit in ("s", "sec"):
        return int(round(val))
    if unit in ("h", "hr"):
        return int(round(val * 3600))
    raise ValueError(f"bad duration unit in {text!r}")


def metres_to_coros_distance(metres: float) -> int:
    """8000 m -> 800000 Coros distance units."""
    return int(round(metres * (CM_PER_KM / 1000)))


# --- HR ---------------------------------------------------------------------

_HR_BPM_RE = re.compile(r"^\s*(\d{2,3})\s*[-–]\s*(\d{2,3})\s*$")
_HR_PCT_RE = re.compile(r"^\s*(\d{1,3})\s*%\s*[-–]\s*(\d{1,3})\s*%\s*$")
_HR_ZONE_RE = re.compile(r"^\s*[Zz](\d)\s*$")

# Default %-of-threshold-HR bands per zone (lower, upper). Overridable via config
# [hr_zones]. These are reasonable Coros-style defaults, not gospel.
DEFAULT_HR_ZONES = {
    1: (50, 72),
    2: (72, 82),
    3: (82, 87),
    4: (87, 92),
    5: (92, 100),
}


def parse_hr_target(text: str, zones: dict | None = None) -> dict:
    """Return the HR intensity fields for an exercise.

    Accepts:
      '145-152'   -> explicit bpm range
      '85%-92%'   -> percent-of-threshold range
      'Z2'        -> zone band looked up in `zones` (or DEFAULT_HR_ZONES)
    """
    text = str(text)
    m = _HR_BPM_RE.match(text)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        lo, hi = min(lo, hi), max(lo, hi)
        return {
            "intensityType": 2,
            "isIntensityPercent": False,
            "intensityValue": lo,
            "intensityValueExtend": hi,
            "intensityPercent": 0,
            "intensityPercentExtend": 0,
        }
    m = _HR_PCT_RE.match(text)
    if not m:
        zm = _HR_ZONE_RE.match(text)
        if zm:
            band = (zones or DEFAULT_HR_ZONES).get(int(zm.group(1)))
            if not band:
                raise ValueError(f"unknown HR zone {text!r}")
            lo, hi = band
            m = True  # signal percent path below
            pct_lo, pct_hi = lo, hi
        else:
            raise ValueError(
                f"bad HR target {text!r}; use '145-152', '85%-92%', or 'Z2'"
            )
    else:
        pct_lo, pct_hi = int(m.group(1)), int(m.group(2))
    pct_lo, pct_hi = min(pct_lo, pct_hi), max(pct_lo, pct_hi)
    return {
        "intensityType": 2,
        "isIntensityPercent": True,
        "intensityPercent": pct_lo * 1000,
        "intensityPercentExtend": pct_hi * 1000,
        "intensityValue": 0,
        "intensityValueExtend": 0,
    }


def parse_pace_target(text: str) -> dict:
    """Return the pace intensity fields for an exercise (intensityType=3)."""
    fast, slow = parse_pace_range(text)
    return {
        "intensityType": 3,
        "isIntensityPercent": False,
        "intensityValue": fast,
        "intensityValueExtend": slow,
        "intensityMultiplier": 1000,
        "intensityDisplayUnit": 1,
        "intensityPercent": 0,
        "intensityPercentExtend": 0,
        "intensityCustom": 0,
        "hrType": 0,
    }
