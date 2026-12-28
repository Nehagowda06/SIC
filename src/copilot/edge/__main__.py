"""Command line for the edge process.

  python -m copilot.edge --home flat-101 run                       a home listed in config/homes.yaml
  python -m copilot.edge --home flat-101.live run                  the real sensors of that home
  python -m copilot.edge --home flat-101.full run                  a virtual board of that home
  python -m copilot.edge run --inventory config/inventory.sim.yaml
  python -m copilot.edge calibrate room1.gas --set r0=9.8 --method "clean air, 30 min mean"
  python -m copilot.edge burn-in-done room1.gas --method "48 h powered, from 2027-01-02"
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from copilot.policy import config_dir, load_building, load_inventory, load_policy
from copilot.sensors.drivers.board import board_copy
from copilot.sensors.drivers.remote import remote_copy
from copilot.store import EdgeStore, db_path, home_db

from .collector import Edge
from .lock import AlreadyRunning, acquire


def _pair(text: str) -> tuple[str, float]:
    key, _, value = text.partition("=")
    return key, float(value)


def home_boards(home) -> dict:
    return home.boards if home else {}


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m copilot.edge", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", help="database file (default: $COPILOT_DB or data/copilot.db)")
    p.add_argument("--home", help="a home from config/homes.yaml: picks its database and inventory")
    p.add_argument("--data-dir", help="where the homes keep their databases (default: data/homes)")
    p.add_argument("--config-dir")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="collect readings and raise alerts")
    run.add_argument("--inventory", help="needed unless --home is given")
    cal = sub.add_parser("calibrate", help="record a calibration")
    cal.add_argument("channel")
    cal.add_argument("--set", dest="values", action="append", type=_pair, required=True, metavar="NAME=VALUE")
    cal.add_argument("--method", required=True)
    burn = sub.add_parser("burn-in-done", help="record that a new sensor finished its first-use burn-in")
    burn.add_argument("channel")
    burn.add_argument("--method", required=True)
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    home = None
    if args.home:
        homes = load_building(args.config_dir).homes
        homes = homes | {f"{k}.live": h for k, h in homes.items() if h.live} | {
            f"{k}.{kind}": h for k, h in homes.items() for kind in h.boards}
        if args.home not in homes:
            p.error(f"there is no home {args.home!r} in homes.yaml. Choose one of: {', '.join(homes)}")
        home = homes[args.home]
    db = home_db(args.home, args.data_dir) if home and not args.db else db_path(args.db)

    if args.command != "run":
        with EdgeStore(db) as store:
            store.init_schema()
            if args.command == "calibrate":
                store.add_calibration(args.channel, "calibration", dict(args.values), args.method)
            else:
                store.add_calibration(args.channel, "burn_in", {}, args.method)
        print("Recorded. Restart the edge process to use it.")
        return 0

    policy = load_policy(args.config_dir)
    if not (args.inventory or home):
        p.error("run needs --inventory, or --home before the command")
    side = args.home.partition(".")[2] if home else ""
    file = args.inventory or config_dir(args.config_dir) / (
        home.live if side == "live" else home.boards[side].inventory if side else home.inventory)
    inventory = load_inventory(file, policy.lexicon)
    if side == "live" and home.live_from == "pi":
        inventory = remote_copy(inventory, db)
    if side in home_boards(home):
        inventory = board_copy(inventory, db)
    try:
        lock = acquire(db)
    except AlreadyRunning as e:
        print(e, file=sys.stderr)
        return 2
    with lock:
        edge = Edge(inventory, policy, db)
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), lambda *_: edge.stop())
        edge.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
