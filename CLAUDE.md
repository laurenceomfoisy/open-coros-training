# open-coros-training — guide for AI agents

This repo is a Python tool that pushes structured workouts to a **Coros** watch via the
unofficial Coros Teams API. **To add/list/delete workouts, use the `coros` CLI — do not
hand-roll API calls.** Reverse-engineered API details: `docs/API.md`.

## Setup (once)
```bash
python3 -m venv .venv && .venv/bin/pip install -e .   # deps: requests, PyYAML
cp config.example.toml config.toml                    # then fill email + password (gitignored)
.venv/bin/coros login                                 # verify auth + show active plan
```
Login must run from a residential IP (Coros 403s datacenter IPs).

## Add workouts
Write a YAML file (see `plans/example.yaml`) and push it:
```bash
.venv/bin/coros push plan.yaml --dry-run      # build & inspect, send nothing (no creds needed)
.venv/bin/coros push plan.yaml --replace      # push; replaces same-name workouts per date
.venv/bin/coros verify plan.yaml              # confirm they landed
.venv/bin/coros exercises <term>              # search the gym/strength catalog
```

## Key facts (all confirmed live; full detail in docs/API.md)
- Pushes target the user's **active in-schedule plan** (resolved via `schedule/query`), not by name.
- Distance targets = `targetType 5` (value = metres*100); time = `targetType 2` (seconds). The
  builder picks per segment: `{distance: ...}` -> distance, `{duration: ...}` -> time.
- Simple runs build as 2 blocks (warm up + training). Tempo/interval/MP reps are distance with
  pace as the rhythm; recovery/warm-up/cool-down are time. Gym = a flat strength list (sportType 4).
- One workout per push call; the tool re-reads `maxIdInPlan` between pushes automatically.
- Pace round-trips exactly; HR bpm is remapped to the account's zones (approximate).
- ⚠️ `coros delete <date>` removes EVERY workout on that date (prompts first). Prefer `push --replace`.
- Workouts reach the watch when the Coros phone app next syncs near the watch.

## Don't
- Don't commit `config.toml` or any credentials (gitignored — keep it that way).
- Don't run login from a cloud/datacenter IP (403).
