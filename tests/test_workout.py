from coros import pace as P
from coros.workout import Segment, WorkoutSpec, assemble_payload, build_program

# originIds that MUST survive cloning (Coros template UUIDs).
ORIGIN = {
    "warmup": "425895398452936705",
    "work": "426109589008859136",
    "recovery": "425895398452936705",
    "cooldown": "425895456971866112",
}


def _pace(t):
    return P.parse_pace_target(t)


def _by_origin(prog, role):
    return next(e for e in prog["exercises"] if e.get("originId") == ORIGIN[role] and not e.get("isGroup"))


def test_simple_run_is_two_block_distance():
    # easy/recovery/long run -> exactly 2 blocks (warm up + training), distance-based.
    spec = WorkoutSpec(
        date=20260604, name="Easy 8k", sport="run",
        work=Segment("work", distance_m=8000, target=_pace("5:50-6:20")),
    )
    prog = build_program(spec)
    assert prog["name"] == "Easy 8k"
    assert prog["sportType"] == 1
    # exactly 2 exercises, NO group: warm up (type 1) + training (type 2)
    assert len(prog["exercises"]) == 2
    assert [e["exerciseType"] for e in prog["exercises"]] == [1, 2]
    assert not any(e.get("isGroup") for e in prog["exercises"])
    wu, tr = prog["exercises"]
    # distance targets: targetType 5, value in 1km==100000 units (metres*100)
    assert wu["targetType"] == 5 and wu["targetValue"] == 100000      # 1 km warm up
    assert tr["targetType"] == 5 and tr["targetValue"] == 700000      # 7 km training
    # pace carried as the rhythm on both blocks
    for e in (wu, tr):
        assert e["intensityType"] == 3 and e["intensityValue"] == 350000
    assert prog["estimatedDistance"] == 800000                        # 8 km preserved
    assert prog["targetType"] == 5
    assert prog["referExercise"]["intensityType"] == 3


def test_interval_uses_group_with_reps():
    spec = WorkoutSpec(
        date=20260606, name="Tempo 3x8", sport="run",
        warmup=Segment("warmup", duration_s=600, target=_pace("6:00-6:30")),
        reps=3,
        work=Segment("work", duration_s=480, target=_pace("5:00-5:10")),
        recovery=Segment("recovery", duration_s=120, target=_pace("6:00-7:00")),
        cooldown=Segment("cooldown", duration_s=600, target=_pace("6:00-6:30")),
    )
    prog = build_program(spec)
    groups = [e for e in prog["exercises"] if e.get("isGroup")]
    assert len(groups) == 1
    assert groups[0]["sets"] == 3
    # group children reference the group id
    children = [e for e in prog["exercises"] if e.get("groupId") == 2]
    assert {c["originId"] for c in children} == {ORIGIN["work"], ORIGIN["recovery"]}
    # total seconds: warmup + 3*(work+rec) + cooldown
    assert prog["duration"] == 600 + 3 * (480 + 120) + 600
    # bar chart excludes the group container
    assert all(b["exerciseType"] != 0 for b in prog["exerciseBarChart"])


def test_hr_workout_two_block_time():
    # duration-prescribed simple run -> 2 blocks, TIME targets (targetType 2)
    spec = WorkoutSpec(
        date=20260605, name="Aerobic", sport="run",
        work=Segment("work", duration_s=2700, target=P.parse_hr_target("145-152")),
    )
    prog = build_program(spec)
    assert len(prog["exercises"]) == 2
    wu, tr = prog["exercises"]
    assert wu["targetType"] == 2 and tr["targetType"] == 2            # time, not distance
    assert wu["targetValue"] == 300 and tr["targetValue"] == 2400     # 5min warm + 40min
    assert tr["intensityType"] == 2 and tr["intensityValue"] == 145   # HR carried
    assert prog["referExercise"]["intensityType"] == 2
    assert prog["duration"] == 2700


def test_distance_interval_uses_distance_targets():
    # tempo/interval reps given in distance -> work block targetType 5; recovery stays time
    spec = WorkoutSpec(
        date=20260606, name="Tempo 4x1km", sport="run",
        warmup=Segment("warmup", duration_s=720, target=_pace("6:00-6:30")),
        reps=4,
        work=Segment("work", distance_m=1000, target=_pace("4:55-5:05")),
        recovery=Segment("recovery", duration_s=90, target=_pace("6:15-6:45")),
        cooldown=Segment("cooldown", duration_s=600, target=_pace("6:00-6:30")),
    )
    prog = build_program(spec)
    work = _by_origin(prog, "work")
    assert work["targetType"] == 5 and work["targetValue"] == 100000  # 1 km
    assert work["intensityType"] == 3 and work["intensityValue"] == P.pace_to_ms_per_km("4:55")
    rec = next(e for e in prog["exercises"] if e["exerciseType"] == 4)
    assert rec["targetType"] == 2 and rec["targetValue"] == 90        # recovery in seconds
    assert [e for e in prog["exercises"] if e.get("isGroup")][0]["sets"] == 4


def test_assemble_payload_wires_ids():
    spec = WorkoutSpec(
        date=20260604, name="Easy", sport="run",
        work=Segment("work", distance_m=8000, target=_pace("5:50-6:20")),
    )
    payload = assemble_payload(
        spec, plan_id="PLAN1", user_id="USER1", id_in_plan=11, status=1, day_no=5
    )
    assert payload["entities"][0]["idInPlan"] == "11"
    assert payload["programs"][0]["idInPlan"] == "11"
    assert payload["versionObjects"][0] == {
        "id": "11", "status": 1, "planProgramId": "11", "planId": "PLAN1"
    }
    assert payload["programs"][0]["planId"] == "PLAN1"
    assert payload["programs"][0]["authorId"] == "USER1"
    assert payload["entities"][0]["operateUserId"] == "USER1"
    assert payload["entities"][0]["happenDay"] == 20260604


def test_bike_swim_raise_until_template_captured():
    spec = WorkoutSpec(
        date=20260604, name="Ride", sport="bike",
        work=Segment("work", duration_s=3600, target=_pace("4:00-4:10")),
    )
    try:
        build_program(spec)
        assert False, "expected NotImplementedError"
    except NotImplementedError as e:
        assert "template" in str(e).lower()
