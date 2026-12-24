"""Development helpers. Not used on the Pi.

  python -m copilot.dev up                         run edge and api together on simulated sensors
  python -m copilot.dev inject gas_rise            inject a fault, even while the api is stopped
  python -m copilot.dev export SESSION out.csv     save a session for the replay driver
"""

from __future__ import annotations

import argparse
import csv
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from copilot import settings
from copilot.policy import load_scenarios
from copilot.store import ApiStore, Store, db_path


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


def up(args) -> int:
    ensure_passcode()
    base = [sys.executable, "-m"]
    db = ["--db", db_path(args.db)]
    edge = subprocess.Popen([*base, "copilot.edge", *db, "run", "--inventory", args.inventory])
    api = subprocess.Popen([*base, "copilot.api", *db, "--port", str(args.port),
                            *(["--provider", args.provider] if args.provider else [])])
    print(f"Monitor:   http://127.0.0.1:{args.port}/\n"
          f"Dashboard: http://127.0.0.1:{args.port}/dashboard/   (Ctrl+C stops both)", flush=True)
    try:
        while True:
            if edge.poll() is not None:
                print("The edge process has stopped.", file=sys.stderr)
                return edge.returncode or 1
            if api.poll() is not None:
                print("The api has stopped. The edge process keeps watching. Ctrl+C to stop it.", file=sys.stderr)
                return edge.wait()
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        for proc in (api, edge):
            if proc.poll() is None:
                proc.terminate()
        for proc in (api, edge):
            proc.wait(timeout=10)


def inject(args) -> int:
    scenarios = load_scenarios()
    if args.scenario not in scenarios:
        print(f"Unknown scenario. Choose one of: {', '.join(scenarios)}", file=sys.stderr)
        return 2
    with ApiStore(db_path(args.db)) as store:
        for i in scenarios[args.scenario].injections:
            store.add_injection(i.channel_id, i.kind, i.value, i.duration_s)
    print(f"Injected: {scenarios[args.scenario].label}")
    return 0


def export(args) -> int:
    with Store(db_path(args.db)) as store, open(args.out, "w", encoding="utf-8", newline="") as f:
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
    sub = p.add_subparsers(required=True)
    u = sub.add_parser("up")
    u.add_argument("--inventory", default="config/inventory.sim.yaml")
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
