"""python -m copilot.api [--homes] [--host 127.0.0.1] [--port 8000] [--provider own,gemini] [--demo [--boards]]"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

from copilot import settings
from copilot.llm import PROVIDERS, create_chain
from copilot.policy import config_dir, load_building, load_cameras, load_demo, load_inventory, load_policy, load_scenarios, load_sounds
from copilot.store import db_path, home_db

from . import demo
from .app import create_app, create_building
from .archive import Archive
from .boards import Boards
from .cameras import Cameras
from .sounds import Sounds
from .eyes import Eyes, eye_folder, ready as can_look
from .library import Library
from .plans import Plans
from .voice import Ears, ear_folder, expected_words


def main() -> int:
    settings.load_env()
    p = argparse.ArgumentParser(prog="python -m copilot.api")
    p.add_argument("--db", help="database file (default: $COPILOT_DB or data/copilot.db)")
    p.add_argument("--homes", action="store_true", help="serve every home in config/homes.yaml, not one database")
    p.add_argument("--data-dir", help="where the homes keep their databases (default: data/homes)")
    p.add_argument("--config-dir")
    p.add_argument("--host", default="127.0.0.1",
                   help="use 0.0.0.0 to reach it from a phone; anyone on that network can then use it")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--provider", default=os.environ.get("COPILOT_PROVIDER") or "template",
                   help=f"{PROVIDERS}. Give several, like own,gemini, and the next is asked when one fails")
    p.add_argument("--demo", action="store_true",
                   help="open every home to anyone who has its address, for the online demo")
    p.add_argument("--boards", action="store_true",
                   help="with --demo: also take readings from the virtual boards (lab/), through a public server")
    args = p.parse_args()
    if args.boards and not args.demo:
        p.error("--boards needs --demo: anyone can send to a virtual board, so it is not for homes where people live")
    args.homes |= args.demo

    policy = load_policy(args.config_dir)
    chain, boards = create_chain(args.provider, policy), None
    kept = Path(home_db("x", args.data_dir) if args.homes else db_path(args.db)).parent
    plans = Plans(kept / "plans", config_dir(args.config_dir) / "plans.yaml")
    library = Library(kept / "manuals", config_dir(args.config_dir) / "manuals")
    ears = Ears(ear_folder(), expected_words(policy.lexicon)) if Ears.ready(ear_folder()) else None
    cameras = sounds = None
    if not args.demo:                    # nobody gives his consent to a page that is open to everyone
        rules = load_cameras(args.config_dir)
        cameras = Cameras(kept / "cameras", rules, Eyes(eye_folder()) if can_look(eye_folder()) else None)
        sounds = Sounds(kept / "sounds", load_sounds(args.config_dir))
    if args.homes:
        config = load_building(args.config_dir)
        where = create_building(config, policy, chain, args.data_dir, boards=args.boards, library=library, ears=ears, plans=plans, cameras=cameras, sounds=sounds,
                                archive=Archive(url) if (url := os.environ.get("COPILOT_HISTORY_URL")) else None)
        if args.boards and config.meet:
            boards = Boards(config.meet, where, {
                (home, kind): load_inventory(config_dir(args.config_dir) / b.inventory, policy.lexicon)
                for home, h in config.homes.items() for kind, b in h.boards.items()})
    else:
        where = db_path(args.db)
    app = create_app(where, policy, chain, load_scenarios(args.config_dir),
                     passcode=demo.passcode() if args.demo else os.environ.get("COPILOT_PASSCODE"), demo=args.demo,
                     controls=load_demo(args.config_dir), relay_token=os.environ.get("COPILOT_RELAY_TOKEN"),
                     boards=boards, library=library, ears=ears, plans=plans, cameras=cameras, sounds=sounds)
    # Browsers hold the live stream open, so do not wait for them when stopping.
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
