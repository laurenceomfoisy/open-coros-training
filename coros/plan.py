"""Parse a YAML plan file into WorkoutSpecs and push them to Coros.

Encodes the hard-won rules from docs/coros-native-push-confirmed.md:
  - one workout per schedule_update call (multi-entity => "Plan data is illegal")
  - idInPlan = maxIdInPlan + 1, re-read fresh before EVERY push (counter is
    monotonic; deletes don't decrement it)
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import yaml

from . import pace as P
from .client import CorosClient, CorosError, _dig
from .workout import GymExercise, Segment, WorkoutSpec, assemble_payload


# --- YAML -> WorkoutSpec ----------------------------------------------------

def _to_yyyymmdd(value) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, (date, datetime)):
        return int(value.strftime("%Y%m%d"))
    s = str(value).strip().replace("-", "")
    if len(s) != 8 or not s.isdigit():
        raise ValueError(f"bad date {value!r}; use YYYY-MM-DD")
    return int(s)


def _parse_target(d: dict | None, hr_zones: dict) -> dict:
    if not d:
        return {}
    if "pace" in d:
        return P.parse_pace_target(str(d["pace"]))
    if "hr" in d:
        return P.parse_hr_target(str(d["hr"]), hr_zones)
    raise ValueError(f"target {d!r} must have 'pace' or 'hr'")


def _parse_segment(role: str, d: dict | None, hr_zones: dict) -> Segment | None:
    if d is None:
        return None
    target = _parse_target(d.get("target"), hr_zones)
    seg = Segment(role=role, target=target)
    if "duration" in d:
        seg.duration_s = P.parse_duration_s(d["duration"])
    if "distance" in d:
        seg.distance_m = P.parse_distance_m(d["distance"])
    if seg.duration_s is None and seg.distance_m is None:
        raise ValueError(f"{role} segment needs 'duration' or 'distance'")
    return seg


def _gym_warmup_cooldown(w: dict, key: str) -> Segment | None:
    """Gym warmup/cooldown: a duration (default 5min). `key: none` disables it."""
    if key in w:
        if w[key] in (None, "none", False):
            return None
        return Segment(role=key, duration_s=P.parse_duration_s(w[key]))
    return Segment(role=key, duration_s=300)  # sensible default


def parse_workout(w: dict, hr_zones: dict) -> WorkoutSpec:
    date_i = _to_yyyymmdd(w["date"])
    name = w.get("name") or "Workout"
    sport = w.get("sport", "run")

    # Gym/strength: a list of exercises (sets x reps, or a timed hold)
    if sport in ("gym", "strength") or "exercises" in w:
        gym = []
        for x in w.get("exercises", []):
            ename = x.get("do") or x.get("name")
            if not ename:
                raise ValueError(f"gym exercise {x!r} needs 'do' (exercise name)")
            hold = P.parse_duration_s(x["hold"]) if "hold" in x else None
            gym.append(GymExercise(
                name=ename, sets=int(x.get("sets", 3)),
                reps=(int(x["reps"]) if "reps" in x else None), hold_s=hold,
            ))
        if not gym:
            raise ValueError(f"gym workout {name!r} needs an 'exercises' list")
        return WorkoutSpec(
            date=date_i, name=name, sport="gym",
            warmup=_gym_warmup_cooldown(w, "warmup"),
            cooldown=_gym_warmup_cooldown(w, "cooldown"),
            gym_exercises=gym, overview=w.get("overview", ""),
        )

    # Form A: a simple run = top-level distance/duration + target -> one work block
    if "work" not in w and ("distance" in w or "duration" in w):
        work = _parse_segment("work", {k: w[k] for k in ("distance", "duration", "target") if k in w}, hr_zones)
        return WorkoutSpec(
            date=date_i, name=name, sport=sport, work=work,
            warmup=_parse_segment("warmup", w.get("warmup"), hr_zones),
            cooldown=_parse_segment("cooldown", w.get("cooldown"), hr_zones),
            overview=w.get("overview", ""),
        )

    # Form B: structured = warmup / repeat+work+recovery / cooldown
    return WorkoutSpec(
        date=date_i,
        name=name,
        sport=sport,
        warmup=_parse_segment("warmup", w.get("warmup"), hr_zones),
        reps=int(w.get("repeat", 1)),
        work=_parse_segment("work", w.get("work"), hr_zones),
        recovery=_parse_segment("recovery", w.get("recovery"), hr_zones),
        cooldown=_parse_segment("cooldown", w.get("cooldown"), hr_zones),
        overview=w.get("overview", ""),
    )


def load_plan_file(path: str | Path, hr_zones: dict | None = None) -> tuple[dict, list[WorkoutSpec]]:
    """Return (plan_meta, [WorkoutSpec...]) from a YAML file."""
    data = yaml.safe_load(Path(path).read_text())
    hr_zones = hr_zones or {}
    plan_meta = data.get("plan", {})
    workouts = [parse_workout(w, hr_zones) for w in data.get("workouts", [])]
    return plan_meta, workouts


# --- plan resolution + push -------------------------------------------------

def _iter_plans(resp: dict):
    """Yield entries from plan_query (saved/library plans)."""
    data = resp.get("data", resp)
    for key in ("dataList", "planList", "plans", "list"):
        if isinstance(data, dict) and isinstance(data.get(key), list):
            yield from data[key]
            return
    if isinstance(data, list):
        yield from data


def _plan_ctx(data: dict, plan_id_override: str | None = None) -> dict:
    return {
        "id": str(plan_id_override or data.get("id") or ""),
        "maxIdInPlan": int(_dig(data, "maxIdInPlan") or 0),
        "pbVersion": int(_dig(data, "pbVersion") or 2),
        "startDay": _dig(data, "startDay"),
    }


def resolve_active_plan(
    client: CorosClient, around_day: int, plan_id_override: str | None = None
) -> dict:
    """Return push context {id, maxIdInPlan, pbVersion, startDay} for the active
    in-schedule plan. The active plan comes from schedule_query, NOT plan_query
    (which lists only saved/library plans)."""
    data = client.active_plan(around_day)
    ctx = _plan_ctx(data, plan_id_override)
    if not ctx["id"]:
        raise CorosError(
            "No active training plan found. Start/resume a plan in the Coros app "
            "or web (t.coros.com) first, or pass --plan-id."
        )
    return ctx


def delete_workouts(
    client: CorosClient,
    id_in_plans: list[int | str],
    *,
    around_day: int,
    plan_id_override: str | None = None,
    on_event=lambda msg: None,
) -> None:
    """Delete workouts by idInPlan (versionObjects status=3 — no entities/programs
    needed). Note: deletion does NOT decrement the plan's maxIdInPlan."""
    ctx = resolve_active_plan(client, around_day, plan_id_override)
    for idp in id_in_plans:
        sid = str(idp)
        payload = {
            "versionObjects": [
                {"id": sid, "planProgramId": sid, "planId": ctx["id"], "status": 3}
            ],
            "pbVersion": ctx["pbVersion"],
        }
        client.schedule_update(payload)
        on_event(f"deleted idInPlan={sid} from plan {ctx['id']}")


def _day_no(start_day, happen_day: int) -> int:
    if not start_day:
        return 1
    try:
        s = datetime.strptime(str(start_day), "%Y%m%d").date()
        h = datetime.strptime(str(happen_day), "%Y%m%d").date()
        return max(1, (h - s).days + 1)
    except ValueError:
        return 1


def _existing_ids_on_date(client: CorosClient, day: int, name: str) -> list:
    """idInPlans of workouts on `day` whose program name == `name` (for --replace).
    Only matches the same name so unrelated workouts on that date are left alone."""
    data = client.active_plan(day)
    prog_name = {p.get("idInPlan"): (p.get("name") or "") for p in data.get("programs", [])}
    return [
        e.get("idInPlan")
        for e in data.get("entities", [])
        if int(e.get("happenDay", 0)) == day
        and prog_name.get(e.get("idInPlan"), "") == name
        and e.get("idInPlan") is not None
    ]


def push_workouts(
    client: CorosClient,
    specs: list[WorkoutSpec],
    *,
    plan_id_override: str | None = None,
    user_id: str | None = None,
    replace: bool = False,
    dry_run: bool = False,
    on_event=lambda msg: None,
) -> list[dict]:
    """Push each spec one at a time into the active plan.

    Re-reads maxIdInPlan from the live plan before EVERY push (the counter is
    monotonic and the server reassigns out-of-sequence ids), and sends one
    workout per call (multi-entity payloads are rejected). Returns the payloads
    sent (or that would be sent, for dry_run).
    """
    if not specs:
        return []
    sent: list[dict] = []
    uid = user_id or client.user_id or "DRYRUN_USER"

    if dry_run:
        for spec in specs:
            payload = assemble_payload(
                spec, plan_id=plan_id_override or "DRYRUN_PLAN", user_id=uid,
                id_in_plan=1, pb_version=2, status=1, day_no=1,
            )
            sent.append(payload)
            on_event(f"[dry-run] would push {spec.date} {spec.name!r}")
        return sent

    for spec in specs:
        if replace:
            dup = _existing_ids_on_date(client, spec.date, spec.name)
            if dup:
                delete_workouts(client, dup, around_day=spec.date,
                                plan_id_override=plan_id_override, on_event=on_event)
        ctx = resolve_active_plan(client, spec.date, plan_id_override)
        id_in_plan = ctx["maxIdInPlan"] + 1
        payload = assemble_payload(
            spec,
            plan_id=ctx["id"],
            user_id=uid,
            id_in_plan=id_in_plan,
            pb_version=ctx["pbVersion"],
            status=1,
            day_no=_day_no(ctx["startDay"], spec.date),
        )
        sent.append(payload)
        client.schedule_update(payload)
        on_event(f"pushed {spec.date} {spec.name!r} -> plan {ctx['id']} idInPlan={id_in_plan}")
    return sent
