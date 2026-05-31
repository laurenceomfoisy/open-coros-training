from coros.workout import GymExercise, WorkoutSpec, assemble_payload, build_program
from coros.plan import parse_workout
from coros import exercises as EX


def test_catalog_resolves_common_names():
    assert EX.resolve_exercise("push_ups")["overview"] == "sid_strength_push_ups"
    assert EX.resolve_exercise("push-ups")["overview"] == "sid_strength_push_ups"  # normalized
    assert EX.resolve_exercise("squats")["id"]  # has a catalog id


def test_unknown_exercise_raises():
    try:
        EX.resolve_exercise("zzznotanexercise")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "unknown gym exercise" in str(e)


def test_build_gym_program_structure():
    spec = WorkoutSpec(
        date=20260531, name="💪 Full Body", sport="gym",
        warmup=__import__("coros.workout", fromlist=["Segment"]).Segment("warmup", duration_s=300),
        cooldown=__import__("coros.workout", fromlist=["Segment"]).Segment("cooldown", duration_s=300),
        gym_exercises=[
            GymExercise("push_ups", sets=3, reps=15),
            GymExercise("plank", sets=3, hold_s=45),
        ],
    )
    prog = build_program(spec)
    assert prog["sportType"] == 4
    assert prog["referExercise"]["intensityType"] == 1
    types = [e["exerciseType"] for e in prog["exercises"]]
    assert types == [1, 2, 2, 3]  # warmup, push-ups, plank, cooldown
    pushups = prog["exercises"][1]
    assert pushups["originId"] == EX.resolve_exercise("push_ups")["id"]
    assert pushups["targetType"] == 3 and pushups["targetValue"] == 15 and pushups["sets"] == 3
    plank = prog["exercises"][2]
    assert plank["targetType"] == 2 and plank["targetValue"] == 45  # timed hold
    assert all(e["intensityType"] == 1 for e in prog["exercises"])


def test_parse_gym_yaml_defaults_warmup_cooldown():
    w = {
        "date": "2026-05-31", "sport": "gym", "name": "Gym",
        "exercises": [{"do": "burpees", "sets": 4, "reps": 12}],
    }
    spec = parse_workout(w, {})
    assert spec.sport == "gym"
    assert spec.warmup is not None and spec.warmup.duration_s == 300  # default 5min
    assert spec.cooldown is not None
    assert spec.gym_exercises[0].name == "burpees"


def test_gym_payload_wires_ids():
    spec = WorkoutSpec(
        date=20260531, name="Gym", sport="gym",
        warmup=None, cooldown=None,
        gym_exercises=[GymExercise("pull_ups", sets=3, reps=8)],
    )
    payload = assemble_payload(spec, plan_id="P", user_id="U", id_in_plan=20, status=1)
    assert payload["programs"][0]["sportType"] == 4
    assert payload["entities"][0]["idInPlan"] == "20"
    assert payload["entities"][0]["sportType"] == 4
    assert payload["versionObjects"][0]["status"] == 1
