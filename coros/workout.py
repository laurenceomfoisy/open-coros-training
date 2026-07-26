"""Build Coros schedule_update payloads by cloning the known-good run template.

Strategy (see docs/coros-native-push-confirmed.md): hand-built programs are
rejected with "Plan data is illegal". So we deep-clone the captured template and
mutate ONLY leaf values — names, targets, per-step duration, and the repeat
group's `sets`. We never invent originIds or restructure beyond dropping template
roles we don't need. The template topology is:

    warmup (top)  ->  group{ work, recovery }  ->  cooldown (top)

A "simple" run (easy/long) uses just one work block. An interval workout uses the
group with sets=reps and a work+recovery pair inside it.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import pace as P
from . import exercises as EX

_TEMPLATE_PATH = Path(__file__).parent / "templates" / "run_default.json"

# sportType codes. run + gym(strength) confirmed live; bike/swim pending capture.
SPORT_TYPES = {"run": 1, "bike": 2, "swim": 3, "gym": 4, "strength": 4}

# Strength catalog ids for the structural roles (stable Coros constants, confirmed live).
STRENGTH_WARMUP_ID = "425898928110747648"
STRENGTH_COOLDOWN_ID = "425898949585584128"
STRENGTH_REST_ID = "426842174601216000"


def load_template() -> dict:
    return json.loads(_TEMPLATE_PATH.read_text())


@dataclass
class Segment:
    """One step of a workout: a target plus a time- or distance-based length."""

    role: str  # warmup | work | recovery | cooldown
    duration_s: int | None = None
    distance_m: float | None = None
    target: dict = field(default_factory=dict)  # intensity fields from pace.py

    def effective_seconds(self) -> int:
        """Target length in seconds (the template uses time targets, targetType=2).

        If only a distance is given, convert it to time using the target pace's
        slow bound so the watch target is never tighter than asked.
        """
        if self.duration_s is not None:
            return self.duration_s
        if self.distance_m is not None:
            slow_ms = self.target.get("intensityValueExtend") or self.target.get(
                "intensityValue"
            )
            if self.target.get("intensityType") == 3 and slow_ms:
                sec_per_km = slow_ms / 1000
                return int(round(self.distance_m / 1000 * sec_per_km))
            # No pace to convert with (e.g. HR target): fall back to ~6:00/km.
            return int(round(self.distance_m / 1000 * 360))
        raise ValueError(f"segment {self.role} has neither duration nor distance")

    def effective_metres(self) -> float:
        if self.distance_m is not None:
            return self.distance_m
        if self.duration_s is not None and self.target.get("intensityType") == 3:
            fast_ms = self.target.get("intensityValue")
            if fast_ms:
                return self.duration_s / (fast_ms / 1000) * 1000
        return 0.0


@dataclass
class GymExercise:
    """One strength exercise: a catalog name + sets, with either reps or a time hold."""

    name: str
    sets: int = 3
    reps: int | None = None
    hold_s: int | None = None


@dataclass
class WorkoutSpec:
    """Normalized, transport-agnostic description of one calendar workout."""

    date: int  # YYYYMMDD
    name: str
    sport: str = "run"
    warmup: Segment | None = None
    reps: int = 1
    work: Segment | None = None
    recovery: Segment | None = None
    cooldown: Segment | None = None
    overview: str = ""
    gym_exercises: list[GymExercise] | None = None  # set for sport == gym

    @property
    def is_interval(self) -> bool:
        return self.reps > 1 or self.recovery is not None


def _apply_target(ex: dict, target: dict) -> None:
    """Overwrite an exercise's intensity fields from a parsed target dict."""
    for k, v in target.items():
        ex[k] = v
    # Pace/HR fields not set by the target should be neutralized to avoid stale
    # template values bleeding through.
    if target.get("intensityType") == 3:  # pace
        ex["isIntensityPercent"] = False
        ex["intensityCustom"] = 0
        ex["hrType"] = 0
    elif target.get("intensityType") == 2:  # HR
        ex["intensityMultiplier"] = 0
        ex["intensityDisplayUnit"] = 0
        # intensityCustom MUST be 0, or the server ignores intensityValue/Extend entirely and
        # substitutes a zone band of its own. Confirmed live 2026-07-26: with the template's
        # value left in place, "145-151", "65%-89%" and even a workout with no target at all
        # all came back as the same 153-161 bpm — which is what made HR targets look like they
        # were being discarded server-side. With intensityCustom=0 the bpm round-trips exactly.
        ex["intensityCustom"] = 0
        # hrType (left as the template's 3) selects the unit the server echoes alongside the
        # bpm: 1 = %max, 2 = %HR-reserve, 3 = %threshold. With intensityCustom=0 the literal
        # bpm round-trips under any of them, so it only affects the displayed percentages.


def _clone_role(template: dict, role: str, ex_id: int, *, group_id="" ) -> dict:
    """Clone the template exercise that plays `role`, with a fresh integer id."""
    roles = template["exerciseRoles"]
    role_def = roles[role]
    src_id = role_def["id"]
    src = next(e for e in template["program"]["exercises"] if e["id"] == src_id)
    ex = copy.deepcopy(src)
    ex["id"] = ex_id
    ex["groupId"] = group_id
    return ex


def _synth(role: str, like: dict, *, duration_s=None, distance_m=None) -> Segment:
    """A synthesized segment reusing another segment's target."""
    return Segment(role=role, target=dict(like), duration_s=duration_s, distance_m=distance_m)


def skeleton_segments(spec: WorkoutSpec) -> tuple[Segment, Segment, Segment, Segment, int]:
    """Return (warmup, work, recovery, cooldown, reps), all non-None.

    SAFETY: the captured-and-accepted template topology is exactly
    warmup -> group{work, recovery} -> cooldown (5 exercises). Hand-built or
    topology-altered programs are rejected ("Plan data is illegal"), so we ALWAYS
    reproduce this exact shape and only mutate leaf values + the group's `sets`.

    - A pure simple run (just a work block) is split into four equal visible
      segments at the same target, so the total distance/time/pace is preserved
      while the topology stays identical to the template (shows as a few laps).
    - A structured/interval workout uses the given segments; any missing
      warmup/recovery/cooldown is synthesized at the work target.
    """
    work = spec.work
    if work is None:
        raise ValueError("workout has no work segment")
    tgt = work.target

    pure_simple = (
        spec.reps == 1
        and spec.recovery is None
        and spec.warmup is None
        and spec.cooldown is None
    )
    if pure_simple:
        if work.duration_s is not None:
            q = max(1, work.duration_s // 4)
            wu = _synth("warmup", tgt, duration_s=q)
            rc = _synth("recovery", tgt, duration_s=q)
            cd = _synth("cooldown", tgt, duration_s=q)
            wk = _synth("work", tgt, duration_s=work.duration_s - 3 * q)
        else:
            total = work.effective_metres() or work.distance_m or 0.0
            q = max(1.0, total / 4)
            wu = _synth("warmup", tgt, distance_m=q)
            rc = _synth("recovery", tgt, distance_m=q)
            cd = _synth("cooldown", tgt, distance_m=q)
            wk = _synth("work", tgt, distance_m=total - 3 * q)
        return wu, wk, rc, cd, 1

    warmup = spec.warmup or _synth("warmup", tgt, duration_s=600)
    recovery = spec.recovery or _synth("recovery", tgt, duration_s=60)
    cooldown = spec.cooldown or _synth("cooldown", tgt, duration_s=600)
    return warmup, work, recovery, cooldown, spec.reps


def _strength_ex(ex_id, exercise_type, origin_id, overview, name, target_type, target_value, sets):
    """Build one strength exercise dict (the field set confirmed accepted live)."""
    return {
        "access": 0, "createTimestamp": 1586360285, "defaultOrder": 0, "equipment": [1],
        "exerciseType": exercise_type, "groupId": "", "hrType": 0, "id": ex_id,
        "intensityCustom": 0, "intensityDisplayUnit": 0, "intensityMultiplier": 0,
        "intensityPercent": 0, "intensityPercentExtend": 0, "intensityType": 1,
        "intensityValue": 0, "intensityValueExtend": 0, "isDefaultAdd": 0, "isGroup": False,
        "isIntensityPercent": False, "name": name, "originId": origin_id, "overview": overview,
        "part": [0], "restType": 1, "restValue": 30, "sets": sets, "sortNo": ex_id,
        "sourceId": "0", "sourceUrl": "", "sportType": 4, "subType": 0, "targetDisplayUnit": 0,
        "targetType": target_type, "targetValue": target_value, "userId": 0, "videoUrl": "",
    }


def build_gym_program(spec: WorkoutSpec, *, resolver=EX.resolve_exercise) -> dict:
    """Build a strength (sportType 4) program: optional warmup, a flat list of
    strength exercises (sets x reps, or a timed hold), optional cooldown.

    Unlike runs, gym programs are accepted as a flat hand-built list (confirmed
    live), so no template-clone constraint applies — but warmup/cooldown/rest use
    the strength catalog's role ids.
    """
    if not spec.gym_exercises:
        raise ValueError("gym workout has no exercises")
    program = copy.deepcopy(load_template()["program"])
    # neutralize run/swim-specific fields carried over from the cloned run template
    program["sourceId"] = "0"
    program["subType"] = 0
    program["distanceDisplayUnit"] = 0
    program["elevGain"] = 0
    program["type"] = 0
    for k in ("poolLength", "poolLengthId", "poolLengthUnit"):
        program[k] = 0
    exercises: list[dict] = []
    total_seconds = 0
    oid = 1

    if spec.warmup:
        secs = spec.warmup.effective_seconds()
        exercises.append(_strength_ex(oid, 1, STRENGTH_WARMUP_ID, "sid_strength_warm_up", "T1120", 2, secs, 1))
        total_seconds += secs
        oid += 1

    for ge in spec.gym_exercises:
        cat = resolver(ge.name)
        if ge.hold_s is not None:
            tt, tv = 2, ge.hold_s
            per_set = ge.hold_s
        else:
            tt = 3  # reps
            tv = ge.reps if ge.reps is not None else (cat.get("targetValue") or 10)
            per_set = (tv or 10) * 3  # ~3s per rep estimate
        exercises.append(_strength_ex(oid, 2, cat["id"], cat["overview"], cat["name"], tt, tv, ge.sets))
        total_seconds += ge.sets * (per_set + 30)  # +30s rest per set
        oid += 1

    if spec.cooldown:
        secs = spec.cooldown.effective_seconds()
        exercises.append(_strength_ex(oid, 3, STRENGTH_COOLDOWN_ID, "sid_strength_cool_down", "T1122", 2, secs, 1))
        total_seconds += secs
        oid += 1

    bar = [
        {"exerciseId": str(e["id"]), "exerciseType": e["exerciseType"], "height": 93,
         "name": e["name"], "targetType": e["targetType"], "targetValue": e["targetValue"],
         "value": e["targetValue"], "width": 25, "widthFill": 0}
        for e in exercises
    ]
    program["exercises"] = exercises
    program["exerciseBarChart"] = bar
    program["exerciseNum"] = len(exercises)
    program["totalSets"] = len(exercises)
    program["sets"] = len(exercises)
    program["name"] = spec.name
    program["overview"] = spec.overview
    program["sportType"] = 4
    program["duration"] = total_seconds
    program["estimatedTime"] = total_seconds
    program["targetType"] = 2
    program["targetValue"] = total_seconds
    program["distance"] = "0.00"
    program["estimatedDistance"] = 0
    program["trainingLoad"] = max(1, total_seconds // 60)
    program["estimatedValue"] = program["trainingLoad"]
    program["referExercise"] = {"intensityType": 1, "hrType": 0, "valueType": 0}
    program["fastIntensityTypeName"] = "custom"
    return program


def build_program(spec: WorkoutSpec, *, template: dict | None = None) -> dict:
    """Return a fully-populated program object (no id/idInPlan/planId yet).

    Runs emit the exact run template topology (warmup, group{work, recovery},
    cooldown); gym/strength dispatches to build_gym_program. bike/swim await a
    captured template.
    """
    if SPORT_TYPES.get(spec.sport) == 4:
        return build_gym_program(spec)
    template = template or load_template()
    if spec.sport != "run":
        raise NotImplementedError(
            f"sport {spec.sport!r}: only 'run' and 'gym' are supported. Capture a "
            "template via sniffer/inject_devtools.js for bike/swim "
            "(see docs/coros-native-push-confirmed.md)."
        )

    return _build_run_program(spec, template)


def _set_run_target(ex: dict, seg: Segment) -> None:
    """Set a run exercise's target from the segment's NATIVE unit:
    distance -> targetType 5 (value in 1km==100000 units, i.e. metres*100);
    duration -> targetType 2 (seconds). Both confirmed live (the distance type and
    unit were verified via /training/program/calculate)."""
    if seg.distance_m is not None:
        ex["targetType"] = 5
        ex["targetValue"] = int(round(seg.distance_m * 100))
        ex["targetDisplayUnit"] = 1  # km
    else:
        ex["targetType"] = 2
        ex["targetValue"] = seg.effective_seconds()
        ex["targetDisplayUnit"] = 0
    _apply_target(ex, seg.target)


def _is_two_block(spec: WorkoutSpec) -> bool:
    """A 2-step run: warm up + training (no repeats / recovery / cooldown). Covers
    plain easy/recovery/long runs (warm-up auto-split from the work distance) AND
    progression runs with an explicit easy block + a different-paced work block
    (e.g. a long run that finishes at marathon pace)."""
    return spec.reps == 1 and spec.recovery is None and spec.cooldown is None


def _split_warmup(work: Segment) -> tuple[Segment, Segment]:
    """Split a simple run into (warm up, training) at the same pace — exactly 2 blocks."""
    if work.distance_m is not None:
        warm = 1000.0 if work.distance_m > 2000 else work.distance_m * 0.2
        return (Segment("warmup", distance_m=round(warm), target=work.target),
                Segment("work", distance_m=round(work.distance_m - warm), target=work.target))
    secs = work.duration_s or 0
    warm = 300 if secs > 1500 else max(60, int(secs * 0.2))
    return (Segment("warmup", duration_s=warm, target=work.target),
            Segment("work", duration_s=secs - warm, target=work.target))


def _finalize_run(program: dict, exercises: list, spec: WorkoutSpec,
                  total_seconds: float, total_metres: float, primary_distance: bool) -> dict:
    program["exercises"] = exercises
    program["exerciseBarChart"] = [
        {"exerciseId": str(e["id"]), "exerciseType": e["exerciseType"], "height": 93,
         "name": e.get("name", ""), "targetType": e.get("targetType", 2),
         "targetValue": e.get("targetValue", 0), "value": e.get("targetValue", 0),
         "width": 25, "widthFill": 0}
        for e in exercises if not e.get("isGroup")
    ]
    n = sum(1 for e in exercises if not e.get("isGroup"))
    program["exerciseNum"] = n
    program["totalSets"] = n
    program["sets"] = n
    program["name"] = spec.name
    program["overview"] = spec.overview
    program["sportType"] = SPORT_TYPES[spec.sport]
    program["duration"] = int(round(total_seconds))
    program["estimatedTime"] = int(round(total_seconds))
    coros_dist = P.metres_to_coros_distance(total_metres)
    program["distance"] = f"{coros_dist:.2f}"
    program["estimatedDistance"] = coros_dist
    if primary_distance:
        program["targetType"] = 5
        program["targetValue"] = coros_dist
    else:
        program["targetType"] = 2
        program["targetValue"] = int(round(total_seconds))
    program["trainingLoad"] = max(1, int(total_seconds) // 60)
    program["estimatedValue"] = program["trainingLoad"]
    tgt = spec.work.target
    if tgt.get("intensityType") == 3:
        program["referExercise"] = {"intensityType": 3, "hrType": 0, "valueType": 0}
        program["fastIntensityTypeName"] = "pace"
    elif tgt.get("intensityType") == 2:
        program["referExercise"] = {"intensityType": 2, "hrType": 3, "valueType": 0}
        program["fastIntensityTypeName"] = "heartRate"
    return program


def _build_run_program(spec: WorkoutSpec, template: dict) -> dict:
    program = copy.deepcopy(template["program"])
    if _is_two_block(spec):
        # 2 blocks: warm up + training. Explicit warm-up (e.g. easy portion of a
        # long run) keeps its own pace; otherwise auto-split the work at one pace.
        if spec.warmup is not None:
            wu, tr = spec.warmup, spec.work
        else:
            wu, tr = _split_warmup(spec.work)
        e_wu = _clone_role(template, "warmup", 1)
        _set_run_target(e_wu, wu)
        e_tr = _clone_role(template, "work", 2)
        _set_run_target(e_tr, tr)
        exercises = [e_wu, e_tr]
        total_seconds = wu.effective_seconds() + tr.effective_seconds()
        total_metres = wu.effective_metres() + tr.effective_metres()
        primary_distance = (spec.work.distance_m is not None) or (wu.distance_m is not None)
        return _finalize_run(program, exercises, spec, total_seconds, total_metres, primary_distance)

    # structured (intervals/tempo/MP): warm up + group{work, recovery} x reps + cool down
    warmup, work, recovery, cooldown, reps = skeleton_segments(spec)
    exercises = []
    e = _clone_role(template, "warmup", 1); _set_run_target(e, warmup); exercises.append(e)
    group = _clone_role(template, "group", 2); group["sets"] = reps; group["isGroup"] = True
    exercises.append(group)
    e = _clone_role(template, "work", 3, group_id=2); _set_run_target(e, work); exercises.append(e)
    e = _clone_role(template, "recovery", 4, group_id=2); _set_run_target(e, recovery); exercises.append(e)
    e = _clone_role(template, "cooldown", 5); _set_run_target(e, cooldown); exercises.append(e)
    total_seconds = (warmup.effective_seconds()
                     + reps * (work.effective_seconds() + recovery.effective_seconds())
                     + cooldown.effective_seconds())
    total_metres = (warmup.effective_metres()
                    + reps * (work.effective_metres() + recovery.effective_metres())
                    + cooldown.effective_metres())
    return _finalize_run(program, exercises, spec, total_seconds, total_metres,
                         work.distance_m is not None)


def build_entity(spec: WorkoutSpec, program: dict, *, day_no: int = 1) -> dict:
    """Build the calendar entity that pairs with a built program."""
    template = load_template()
    entity = copy.deepcopy(template["entity"])
    entity["happenDay"] = spec.date
    entity["dayNo"] = day_no
    entity["name"] = spec.name
    entity["overview"] = spec.overview
    entity["sportType"] = SPORT_TYPES[spec.sport]
    # bar chart on the entity mirrors the program's (used for the calendar tile)
    entity["exerciseBarChart"] = copy.deepcopy(program["exerciseBarChart"])
    secs = program["duration"]
    if SPORT_TYPES.get(spec.sport) == 4:  # gym: no distance
        entity["iconConfig"] = {
            "name": "gym", "icon": "iconfont-sport icon-gym", "type": 4,
            "color": "#888888", "label": "",
        }
        entity["listItem"] = [
            {"program_value": _hms(secs), "sport_value": "00:00:00"},
            {"program_value": f"{program['trainingLoad']} TL", "sport_value": "0 TL"},
        ]
        return entity
    km = program["estimatedDistance"] / P.CM_PER_KM
    entity["listItem"] = [
        {"program_value": _hms(secs), "sport_value": "00:00:00"},
        {"program_value": f"{km:.2f} km", "sport_value": "0.00 km"},
        {"program_value": f"{program['trainingLoad']} TL", "sport_value": "0 TL"},
    ]
    return entity


def _hms(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def assemble_payload(
    spec: WorkoutSpec,
    *,
    plan_id: str,
    user_id: str,
    id_in_plan: int,
    pb_version: int = 2,
    status: int = 1,
    day_no: int = 1,
) -> dict:
    """Build the full schedule_update body for one workout (one entity)."""
    program = build_program(spec)
    entity = build_entity(spec, program, day_no=day_no)

    sid = str(id_in_plan)
    entity.update(
        {
            "idInPlan": sid,
            "planProgramId": sid,
            "planId": plan_id,
            "operateUserId": user_id,
        }
    )
    program.update(
        {
            "idInPlan": sid,
            "planId": plan_id,
            "authorId": user_id,
            "userId": user_id,
            "pbVersion": pb_version,
        }
    )
    return {
        "entities": [entity],
        "programs": [program],
        "versionObjects": [
            {
                "id": sid,
                "status": status,
                "planProgramId": sid,
                "planId": plan_id,
            }
        ],
        "pbVersion": pb_version,
    }
