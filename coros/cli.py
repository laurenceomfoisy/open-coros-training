"""Command-line interface.

  coros login                      # Phase-0 gate: verify pure-Python auth works
  coros plans                      # list your training plans
  coros push PLAN.yaml [--dry-run] # push every workout in a YAML file
  coros list [--days N]            # show scheduled workouts (default: next 14 days)
  coros verify PLAN.yaml           # check the file's workouts landed on the calendar
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from datetime import date as _date

from .client import CorosClient, CorosError
from .config import load_config
from .plan import (
    delete_workouts,
    load_plan_file,
    push_workouts,
    resolve_active_plan,
    _iter_plans,
    _to_yyyymmdd,
)


def _client(cfg) -> CorosClient:
    c = CorosClient()
    c.login(cfg.email, cfg.password_md5, cfg.user_id)
    return c


def _today() -> int:
    return int(_date.today().strftime("%Y%m%d"))


def cmd_login(args) -> int:
    cfg = load_config()
    c = CorosClient()
    c.login(cfg.email, cfg.password_md5, cfg.user_id)
    print(f"login OK  user_id={c.user_id}  token={c.access_token[:12]}…")
    try:
        ctx = resolve_active_plan(c, _today())
        print(f"active plan: id={ctx['id']}  maxIdInPlan={ctx['maxIdInPlan']}  "
              f"pbVersion={ctx['pbVersion']}  startDay={ctx['startDay']}")
    except CorosError as e:
        print(f"active plan: {e}")
    return 0


def cmd_plans(args) -> int:
    cfg = load_config()
    c = _client(cfg)
    print("saved/library plans (plan_query):")
    for p in _iter_plans(c.plan_query()):
        print(f"  id={p.get('id')}  name={p.get('name')!r}  author={p.get('authorId')}  "
              f"start={p.get('startDay')}  end={p.get('endDay')}")
    try:
        ctx = resolve_active_plan(c, _today())
        print(f"active plan (push target): id={ctx['id']}  maxIdInPlan={ctx['maxIdInPlan']}")
    except CorosError as e:
        print(e)
    return 0


def cmd_push(args) -> int:
    # dry-run should work before any config exists, so users can inspect payloads
    try:
        cfg = load_config()
        hr_zones, user_id = cfg.hr_zones, cfg.user_id
    except FileNotFoundError:
        if not args.dry_run:
            raise
        cfg, hr_zones, user_id = None, {}, ""
    _, specs = load_plan_file(args.file, hr_zones)
    if not specs:
        print("no workouts in file", file=sys.stderr)
        return 1
    if args.dry_run:
        payloads = push_workouts(
            CorosClient(), specs, plan_id_override=args.plan_id,
            user_id=user_id or "DRYRUN_USER", dry_run=True, on_event=print,
        )
        if args.show:
            print(json.dumps(payloads[args.show - 1], indent=2))
        return 0
    c = _client(cfg)
    print(f"pushing {len(specs)} workout(s) into your active plan…")
    push_workouts(c, specs, plan_id_override=args.plan_id, replace=args.replace, on_event=print)
    print("done — opens on the watch when the Coros phone app next syncs nearby")
    return 0


def cmd_list(args) -> int:
    cfg = load_config()
    c = _client(cfg)
    start = date.today()
    end = start + timedelta(days=args.days)
    resp = c.schedule_query(int(start.strftime("%Y%m%d")), int(end.strftime("%Y%m%d")))
    print(json.dumps(resp.get("data", resp), indent=2)[:4000])
    return 0


def cmd_delete(args) -> int:
    cfg = load_config()
    c = _client(cfg)
    day = _to_yyyymmdd(args.date)
    data = c.active_plan(day)
    ids = [e.get("idInPlan") for e in data.get("entities", [])
           if int(e.get("happenDay", 0)) == day and e.get("idInPlan") is not None]
    if not ids:
        print(f"no workouts found on {day}")
        return 0
    names = [e.get("name") or "(unnamed)" for e in data.get("entities", [])
             if int(e.get("happenDay", 0)) == day]
    print(f"about to delete {len(ids)} workout(s) on {day} (idInPlan {ids}):")
    for n in names:
        print(f"    - {n}")
    if not args.yes:
        try:
            if input("proceed? [y/N] ").strip().lower() not in ("y", "yes"):
                print("aborted")
                return 0
        except EOFError:
            print("aborted (non-interactive; pass --yes to confirm)")
            return 0
    delete_workouts(c, ids, around_day=day, plan_id_override=args.plan_id, on_event=print)
    return 0


def cmd_strava(args) -> int:
    from . import strava
    s = strava.summarize(args.days)
    if args.json:
        print(json.dumps(s, indent=2))
    else:
        print(strava.format_summary(s))
    return 0


def cmd_exercises(args) -> int:
    from . import exercises as EX
    hits = EX.search(args.term) if args.term else EX.load_catalog()
    print(f"{len(hits)} strength exercise(s):")
    for e in sorted(hits, key=lambda x: x.get("key") or ""):
        print(f"  {e['key']}")
    return 0


def cmd_verify(args) -> int:
    cfg = load_config()
    _, specs = load_plan_file(args.file, cfg.hr_zones)
    if not specs:
        print("no workouts in file", file=sys.stderr)
        return 1
    c = _client(cfg)
    days = sorted({s.date for s in specs})
    resp = c.schedule_query(min(days), max(days))
    body = json.dumps(resp, ensure_ascii=False).lower()  # keep unicode (emoji names)
    ok = True
    for s in specs:
        present = s.name.lower() in body
        print(f"  {'✓' if present else '✗'} {s.date} {s.name!r}")
        ok = ok and present
    print("all present" if ok else "SOME MISSING")
    return 0 if ok else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="coros", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("login", help="verify auth + list plans (Phase-0 gate)")
    sub.add_parser("plans", help="list training plans")

    pp = sub.add_parser("push", help="push workouts from a YAML file")
    pp.add_argument("file")
    pp.add_argument("--dry-run", action="store_true", help="build payloads, send nothing")
    pp.add_argument("--plan-id", help="override the plan to push into")
    pp.add_argument("--show", type=int, metavar="N", help="dry-run: dump the Nth payload JSON")
    pp.add_argument("--replace", action="store_true",
                    help="first delete same-name workouts on each date (idempotent re-push)")

    pl = sub.add_parser("list", help="show scheduled workouts")
    pl.add_argument("--days", type=int, default=14)

    pd = sub.add_parser(
        "delete",
        help="delete EVERY workout on a date (incl. ones you didn't push)",
    )
    pd.add_argument("date", help="YYYY-MM-DD")
    pd.add_argument("--plan-id", help="override the plan")
    pd.add_argument("--yes", action="store_true", help="skip the confirmation prompt")

    pv = sub.add_parser("verify", help="check a file's workouts are on the calendar")
    pv.add_argument("file")

    pe = sub.add_parser("exercises", help="search the strength catalog for gym workouts")
    pe.add_argument("term", nargs="?", default="", help="filter, e.g. 'squat'")

    ps = sub.add_parser("strava", help="summarize recent Strava training (for the coach)")
    ps.add_argument("--days", type=int, default=21)
    ps.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    args = p.parse_args(argv)
    handler = {
        "login": cmd_login,
        "plans": cmd_plans,
        "push": cmd_push,
        "list": cmd_list,
        "delete": cmd_delete,
        "verify": cmd_verify,
        "exercises": cmd_exercises,
        "strava": cmd_strava,
    }[args.cmd]
    try:
        return handler(args)
    except (CorosError, FileNotFoundError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
