"""python -m copilot.api [--host 127.0.0.1] [--port 8000] [--provider template]"""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn

from copilot import settings
from copilot.llm import PROVIDERS, create_provider
from copilot.policy import load_kpis, load_policy, load_scenarios
from copilot.store import db_path

from .app import create_app


def main() -> int:
    settings.load_env()
    p = argparse.ArgumentParser(prog="python -m copilot.api")
    p.add_argument("--db", help="database file (default: $COPILOT_DB or data/copilot.db)")
    p.add_argument("--config-dir")
    p.add_argument("--eval-dir", default="data/eval", help="where `python -m eval.run` saved its results")
    p.add_argument("--host", default="127.0.0.1",
                   help="use 0.0.0.0 to reach it from a phone; anyone on that network can then use it")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--provider", default=os.environ.get("COPILOT_PROVIDER") or "template",
                   help=PROVIDERS)
    args = p.parse_args()

    policy = load_policy(args.config_dir)
    app = create_app(db_path(args.db), policy, create_provider(args.provider, policy), load_scenarios(args.config_dir),
                     passcode=os.environ.get("COPILOT_PASSCODE"), kpis=load_kpis(args.config_dir), eval_dir=args.eval_dir)
    # Browsers hold the live stream open, so do not wait for them when stopping.
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
