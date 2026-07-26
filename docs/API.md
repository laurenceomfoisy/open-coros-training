# Coros native API — confirmed LIVE (2026-05-30 → 05-31)

Verified end-to-end against a real account with the `coros` Python tool. These
supersede the earlier "shape unknown / needs recon" notes.

## Endpoints used (base `https://teamapi.coros.com`)
| Method | Path | Use |
|---|---|---|
| POST | `/account/login` | login → accessToken (md5 pwd, accountType 2) |
| GET | `/training/schedule/query?startDate=&endDate=` | active plan + its entities/programs (push target) |
| POST | `/training/schedule/update` | create / update / delete a scheduled workout |
| POST | `/training/program/calculate` | server computes planDistance/planDuration/TL from a program |
| GET | `/training/exercise/query` | full exercise catalog (incl. 382 strength, sportType 4) |
| POST | `/training/plan/query` | saved/library plans only (NOT the active plan) |

Auth headers on every call: `accessToken: <token>`, `YFHeader: {"userId": <id>}`.

## Auth (confirmed)
- `POST https://teamapi.coros.com/account/login`, body
  `{"account": <email>, "accountType": 2, "pwd": <md5hex>}`.
  Valid creds → `result:0000` + `data.accessToken` (+ `data.userId`). Bad creds → `result:1030`.
- All authenticated calls: headers `accessToken: <token>` and `YFHeader: {"userId": <id>}`.
  **No CSRF and no request signing on `teamapi`.** A residential IP is not blocked
  (the `t.coros.com/api/login` UI endpoint *does* require a CSRF token — unusable headless).

## Finding the plan to push into (confirmed)
- `POST /training/plan/query` lists only **saved/library** plans — it returned only the
  read-only Intervals-synced plan (`authorId 10110`), NOT the active one. Don't use it to
  resolve the push target.
- `GET /training/schedule/query?startDate=YYYYMMDD&endDate=YYYYMMDD` returns the **active
  in-schedule plan** as `data` (id, `maxIdInPlan`, `pbVersion`, `startDay`, entities, programs).
  - Param names are `startDate`/`endDate` (camelCase). `startDay`/`endDay` → `1001 Service exceptions`.
  - The range is limited: a multi-year span → `5011 "The date is out of range"`. A ~90-day
    window works. The tool queries ±45 days around the workout date.

## Pushing a workout (confirmed)
- `POST /training/schedule/update` with one entity + one program + one versionObject (status 1).
- `planId: ""` is accepted and auto-targets the active plan; the server assigns the real
  `idInPlan = maxIdInPlan + 1` regardless of what you send (it reassigns out-of-sequence ids).
  The tool still sends the real `planId` and the correct `idInPlan` (re-read fresh each push).
- `pbVersion` need not match the plan's (pushed with 2 against a plan at 9; accepted) — the tool
  reads and sends the plan's current `pbVersion` anyway.
- **Pace targets round-trip exactly**: `intensityType:3`, `intensityValue`/`intensityValueExtend`
  in ms/km were stored verbatim (e.g. 350000–380000 = 5:50–6:20/km). `referExercise.intensityType:3`.
- **Intervals**: a repeat group with `sets:3` stored correctly; the server relinked child
  `groupId` to the group's server-assigned id.
- **HR targets ARE exact — but only with `intensityCustom: 0`** (corrected 2026-07-26; the
  earlier note here said HR was approximate, and that was our bug, not the server's).
  `intensityType:2` with `intensityCustom` left at the template's value makes the server ignore
  `intensityValue`/`intensityValueExtend` completely and substitute a zone band of its own —
  which is why `145–152` came back as `153–161`. The giveaway: `145-152` bpm, `65%-89%`, and a
  workout with **no target at all** all stored as the *same* `153–161`. With
  `intensityCustom: 0`, bpm round-trips verbatim (verified: `100-144`, `145-151`, `110-155`,
  `120-151`, `170-180`).
- **`hrType` selects the unit the server echoes** next to the bpm: `1` = %max, `2` = %HR-reserve,
  `3` = %threshold. With `intensityCustom: 0` the literal bpm survives under all three, so this
  only affects the displayed percentages. Reading the echoed percentages back is a handy way to
  recover the account's configured Max / resting / threshold HR without scraping the profile.
- **`intensityCustom: 1` forces zone-based**: input is ignored entirely and the server writes a
  fixed zone band (observed Z1 for every input we tried).
- The server recomputes `distance`/`trainingLoad` from the time targets + pace; our submitted
  estimates are advisory.

## Run target types (confirmed 2026-05-31 via /training/program/calculate)
- `targetType: 2` = **time**; `targetValue` in seconds.
- `targetType: 5` = **distance**; `targetValue` in the 1km==100000 unit (metres*100; 6 km = 600000).
  `targetType: 1/3/4` are NOT distance (calculate returns 0). `targetDisplayUnit:1`=km.
- A run program is accepted as **just 2 blocks** (warm up exerciseType 1 + training exerciseType 2,
  no group, no cooldown) — the 4/5-slot template clone is NOT required for runs after all.
- The tool now builds simple runs (easy/recovery/long) as 2-block distance; tempo/interval/MP work
  reps as distance (pace = rhythm) with time recovery/warm-up/cool-down. See coros/workout.py.

## Deleting (confirmed)
- `POST /training/schedule/update` with only `versionObjects:[{id, planProgramId, planId, status:3}]`
  + `pbVersion`. Returns `0000`. Deletion is **hard** (not retrievable via read) and does **not**
  decrement `maxIdInPlan`.
- ⚠️ `coros delete <date>` removes EVERY workout on that date, including ones you didn't push.

## Gym / strength (sportType 4) — confirmed live
- `sportType: 4` is gym/strength. `GET /training/exercise/query` returns the ~400-exercise
  catalog (382 strength); strength entries carry a stable `id` used as the program's `originId`.
  Snapshotted to `coros/templates/strength_catalog.json`.
- Strength role ids: warmup `425898928110747648`, cooldown `425898949585584128`, rest `426842174601216000`.
- Strength exercises use `exerciseType:2, intensityType:1, isIntensityPercent:false`; reps =
  `targetType:3` + `targetValue`; timed hold = `targetType:2` + seconds; `sets` = N; `restValue` seconds.
- **Gym programs are accepted hand-built as a flat top-level list** (warmup + N exercises +
  cooldown) — the "clone a template / Plan data is illegal" constraint that applies to runs did
  NOT apply here. `referExercise.intensityType:1`. Confirmed: single-exercise and multi-exercise
  both stored `0000` and round-tripped (sets/reps/holds intact).

## Still not solved
- No working server-side watch-push (`/training/plan/sync` errors); the watch pulls when the
  phone app next opens nearby.
- `POST /training/plan/add` payload shape unknown (`1031 Parameter input error`) — not needed,
  since schedule/update auto-targets the active plan.
- Non-run sport *templates* beyond run + gym (e.g. bike/swim structured workouts) remain uncaptured.
  (Distance vs. time targets are now solved — see "Run target types" above.)
