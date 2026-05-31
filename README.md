# open-coros-training

Push **structured running & gym workouts** (with pace, distance, and rep targets) to a
**Coros** watch from the command line or your own scripts/agents — by driving the same
internal API the Coros Teams web app uses.

> ⚠️ **Unofficial & unaffiliated.** This project is **not** affiliated with, authorized by, or
> endorsed by Coros. It talks to a private, undocumented API that was observed by inspecting the
> Coros Teams web app. It may break at any time, and using it may be against Coros's Terms of
> Service. **Use at your own risk.** No warranty (see LICENSE).

## What it does
- Define workouts in simple **YAML** (easy/long/recovery runs, tempo/interval/MP sessions, and
  full-body gym sessions) and push them onto your Coros training calendar.
- Pace targets (min/km), distance or time targets, repeat groups, and strength exercises from
  the Coros catalog — all rendered natively on the watch.
- List, verify, and delete scheduled workouts.

## Install
```bash
git clone https://github.com/<you>/open-coros-training
cd open-coros-training
python3 -m venv .venv && .venv/bin/pip install -e .
```

## Configure
```bash
cp config.example.toml config.toml      # config.toml is gitignored
# edit config.toml: your Coros account email + password, and plan name
```
Your password is MD5-hashed locally before it is sent; nothing is stored in the repo.

> **Login only works from a residential IP.** Coros returns 403 on `/account/login` from
> datacenter/cloud IPs, so run it from a home connection, not a server/CI.

## Usage
```bash
coros login                         # verify auth + show your active plan
coros push plan.yaml --dry-run      # build & inspect payloads, send nothing
coros push plan.yaml --replace      # push (idempotent: replaces same-name workouts per day)
coros verify plan.yaml              # confirm the workouts landed
coros list --days 14                # show scheduled workouts
coros delete 2026-06-10             # delete EVERY workout on a date (prompts first)
coros exercises squat               # search the strength catalog (for gym workouts)
coros strava --days 21              # summarize recent Strava training (optional; see below)
```

## Workout YAML
```yaml
plan: {name: "Training"}            # pushes target your active in-schedule plan
workouts:
  # simple run -> warm-up + training, distance-based
  - {date: 2026-06-04, name: "Easy 8k", distance: 8km, target: {pace: "5:50-6:20"}}

  # interval/tempo -> distance reps at pace, easy recovery jogs
  - date: 2026-06-06
    name: "Tempo 4x1km"
    warmup:   {duration: 12min, target: {pace: "6:00-6:30"}}
    repeat: 4
    work:     {distance: 1km,  target: {pace: "4:45-4:55"}}
    recovery: {duration: 90s,  target: {pace: "6:30-7:00"}}
    cooldown: {duration: 10min, target: {pace: "6:00-6:30"}}

  # gym / strength -> flat exercise list (sets x reps, or a timed hold)
  - date: 2026-06-05
    sport: gym
    name: "Full Body"
    warmup: 5min
    exercises:
      - {do: push_ups, sets: 3, reps: 15}
      - {do: squats,   sets: 3, reps: 20}
      - {do: plank,    sets: 3, hold: 45s}
    cooldown: 5min
```
Targets: `{pace: "M:SS-M:SS"}` (per km, distance target) or `{hr: "145-152"}` / `{hr: "Z2"}`.
Sports: `run` and `gym` are supported; `bike`/`swim` need a captured template (see `docs/API.md`).
See `plans/example.yaml` for a fuller sample.

## Strava (optional)
`coros strava` summarizes recent training. It reads OAuth creds from
`~/.config/coros/strava.json` (gitignored, never committed) and auto-refreshes the token.

## How it works / API notes
`docs/API.md` documents the reverse-engineered endpoints, auth, target-type encodings, and the
gotchas (one workout per call, `idInPlan` sequencing, distance vs. time `targetType`, gym
`sportType`, etc.). The browser XHR sniffer used to discover it is in `sniffer/`.

## Limitations
- Login requires a residential IP (above).
- HR targets are approximate — the watch remaps bpm to your account's zones.
- Workouts reach the watch when the Coros phone app next syncs with the watch nearby (no
  server-side push endpoint was found).
- Tested with running + gym; other sports are untested.

## License
MIT — see [LICENSE](LICENSE).
