"""Development helpers. Not used on the Pi.

  python -m copilot.dev up                         one simulated home: edge and api together
  python -m copilot.dev up --homes                 every home in config/homes.yaml, behind one dashboard
  python -m copilot.dev up --demo                  the same, with every screen open: one address for each tenant
  python -m copilot.dev up --demo --boards         and with the virtual boards in lab/
  python -m copilot.dev inject gas_rise            inject a fault, even while the api is stopped
  python -m copilot.dev --home flat-201 inject gas_rise
  python -m copilot.dev export SESSION out.csv     save a session for the replay driver
"""

from __future__ import annotations

import argparse
import csv
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from copilot import settings
from copilot.policy import load_building, load_scenarios
from copilot.store import ApiStore, Store, db_path, home_db


def ensure_passcode() -> None:
    """Write a random dashboard passcode to `.env` the first time. It is never printed."""
    settings.load_env()
    if os.environ.get("COPILOT_PASSCODE"):
        return
    env = Path(".env")
    text = env.read_text(encoding="utf-8") if env.exists() else ""
    kept = [line for line in text.splitlines() if not line.startswith("COPILOT_PASSCODE=")]
    code = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))
    env.write_text("\n".join([*kept, f"COPILOT_PASSCODE={code}", ""]), encoding="utf-8")
    print("Wrote a new dashboard passcode to .env (COPILOT_PASSCODE).", flush=True)


def database(args) -> str:
    return home_db(args.home, args.data_dir) if args.home else db_path(args.db)


def chosen(db: str) -> str | None:
    try:
        with Store(db) as store:
            return store.mode()
    except sqlite3.OperationalError:         # the file is new, and its tables are not there yet
        return None


def board_sends(db: str) -> bool:
    try:
        with Store(db) as store:
            return bool(store.remote_readings())
    except sqlite3.OperationalError:         # the file is new, and its tables are not there yet
        return False


def up(args) -> int:
    args.demo |= args.boards
    if not args.demo:                        # the open demo makes its own, and shows it
        ensure_passcode()
    base = [sys.executable, "-m"]
    args.homes |= args.demo
    if args.demo and not args.data_dir:
        args.data_dir = "data/demo"          # visitors never touch the homes you work with
    folder = ["--data-dir", args.data_dir] if args.data_dir else []
    if args.homes:
        homes = load_building().homes
        edge = lambda h: subprocess.Popen([*base, "copilot.edge", "--home", h, *folder, "run"])  # noqa: E731
        edges = {h: edge(h) for h in homes}
        edges |= {f"{h}.live": edge(f"{h}.live") for h, c in homes.items() if c.live and c.live_from == "here"}
        # Readings from a Pi elsewhere need nobody here until the manager chooses Live, so a small server stays quiet.
        waiting = {f"{h}.live" for h, c in homes.items() if c.live and c.live_from == "pi"}
        if args.boards:
            waiting |= {f"{h}.{kind}" for h, c in homes.items() for kind in c.boards}
        where = ["--homes", *folder]
    else:
        db, waiting = ["--db", db_path(args.db)], set()
        edges = {"home": subprocess.Popen([*base, "copilot.edge", *db, "run", "--inventory", args.inventory])}
        where = db
    api = subprocess.Popen([*base, "copilot.api", *where, "--host", args.host, "--port", str(args.port),
                            *(["--demo"] if args.demo else []), *(["--boards"] if args.boards else []),
                            *(["--provider", args.provider] if args.provider else [])])
    if args.demo:
        print(f"Dashboard, with the way to every tenant's screen: http://127.0.0.1:{args.port}/   (Ctrl+C stops everything)", flush=True)
    else:
        print(f"Monitor:   http://127.0.0.1:{args.port}/\n"
              f"Dashboard: http://127.0.0.1:{args.port}/dashboard/   (Ctrl+C stops everything)", flush=True)
    if args.homes and not args.demo:
        print("The dashboard opens each tenant's screen. Another device needs a code once: Screens, then Connect a screen.", flush=True)
    news = {name: f"The edge process of {name} has stopped. Nothing watches it now." for name in edges} | {
        "api": "The api has stopped. The edge processes keep watching. Ctrl+C to stop them."}
    try:
        while any(e.poll() is None for e in edges.values()):
            for name, proc in (*edges.items(), ("api", api)):
                if proc.poll() is not None and name in news:
                    print(news.pop(name), file=sys.stderr)
            for name in list(waiting):
                h, _, side = name.partition(".")
                # A board starts its edge process as soon as it sends, so it is ready when somebody chooses it.
                if chosen(home_db(h, args.data_dir)) == side or side != "live" and board_sends(home_db(name, args.data_dir)):
                    waiting.remove(name)
                    edges[name] = edge(name)
            time.sleep(0.5)
        print("No edge process is left, so nothing is watched.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        procs = [api, *edges.values()]
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in procs:
            proc.wait(timeout=10)


def inject(args) -> int:
    scenarios = load_scenarios()
    if args.scenario not in scenarios:
        print(f"Unknown scenario. Choose one of: {', '.join(scenarios)}", file=sys.stderr)
        return 2
    with ApiStore(database(args)) as store:
        status = store.edge_status()
        inventory = store.inventory(status["inventory_hash"]) if status else None
        targets = [(i, i.target(inventory) if inventory else None) for i in scenarios[args.scenario].injections]
        if not all(cid for _, cid in targets):
            print("This home has no sensor for that, or its edge process has never run.", file=sys.stderr)
            return 1
        for i, cid in targets:
            store.add_injection(cid, i.kind, i.value, i.duration_s)
    print(f"Injected: {scenarios[args.scenario].label}")
    return 0


def export(args) -> int:
    with Store(database(args)) as store, open(args.out, "w", encoding="utf-8", newline="") as f:
        rows = store.export_rows(args.session).fetchall()
        if not rows:
            print("No readings for that session.", file=sys.stderr)
            return 1
        out = csv.writer(f)
        out.writerow(["t_s", "channel_id", "value", "raw", "error"])
        start = rows[0]["mono_ns"]
        for r in rows:
            out.writerow([f"{(r['mono_ns'] - start) / 1e9:.3f}", r["channel_id"], r["value"], r["raw"], r["error"]])
    print(f"Wrote {len(rows)} readings to {args.out}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m copilot.dev", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", help="database file (default: $COPILOT_DB or data/copilot.db)")
    p.add_argument("--home", help="a home from config/homes.yaml, instead of --db")
    p.add_argument("--data-dir", help="where the homes keep their databases (default: data/homes)")
    sub = p.add_subparsers(required=True)
    u = sub.add_parser("up")
    u.add_argument("--inventory", default="config/inventory.sim.yaml")
    u.add_argument("--homes", action="store_true", help="run every home in config/homes.yaml")
    u.add_argument("--demo", action="store_true", help="--homes, with every screen open to anyone who has the address")
    u.add_argument("--boards", action="store_true", help="--demo, and the virtual boards (lab/) through a public server")
    u.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to let other devices in")
    u.add_argument("--port", type=int, default=8000)
    u.add_argument("--provider", help="overrides COPILOT_PROVIDER in .env")
    u.set_defaults(func=up)
    i = sub.add_parser("inject")
    i.add_argument("scenario")
    i.set_defaults(func=inject)
    x = sub.add_parser("export")
    x.add_argument("session")
    x.add_argument("out")
    x.set_defaults(func=export)
    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
