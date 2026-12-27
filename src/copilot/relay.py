"""Runs on a Raspberry Pi: sends its newest live readings to a dashboard somewhere else.

  python -m copilot.relay --home flat-101 --to https://our-demo.onrender.com

It only reads the Pi's own database, so it cannot disturb the sensors or the alarm there.
Needs COPILOT_RELAY_TOKEN in .env, the same secret as on the other side.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from copilot import settings
from copilot.contracts import Flag, Origin, RemoteReading
from copilot.store import Clock, Store, home_db

log = logging.getLogger("copilot.relay")
OLD_S = 60.0


def newest(store: Store, clock) -> list[RemoteReading]:
    """The last reading of every channel. Only live ones: a simulated value must never arrive as a real one."""
    status, out = store.edge_status(), []
    if status is None:
        return out
    for c in store.inventory(status["inventory_hash"]).channels:
        for o in store.recent(c.channel_id, clock.boot_id, limit=1):
            age_s = (clock.mono_ns() - o.mono_ns) / 1e9
            if o.origin is not Origin.LIVE or not 0 <= age_s <= OLD_S:
                continue
            warming = Flag.WARMING_UP in o.flags
            out.append(RemoteReading(channel_id=o.channel_id, value=None if warming else o.value, raw=o.raw,
                                     error="the sensor is warming up" if warming else o.error, age_s=age_s))
    return out


def private(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return host == "localhost" or host.endswith(".local")


def send(url: str, token: str, readings: list[RemoteReading]) -> None:
    body = json.dumps([r.model_dump() for r in readings]).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=60):       # a free server may need a minute to wake up
        pass


def main() -> int:
    settings.load_env()
    p = argparse.ArgumentParser(prog="python -m copilot.relay", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", required=True, help="which home these sensors are in, such as flat-101")
    p.add_argument("--as", dest="online", help="what that home is called on the dashboard, if not the same")
    p.add_argument("--to", required=True, help="address of the dashboard")
    p.add_argument("--data-dir", help="where the homes keep their databases (default: data/homes)")
    p.add_argument("--every", type=float, default=1.0, help="seconds between two sends")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token, to = os.environ.get("COPILOT_RELAY_TOKEN"), urlsplit(args.to)
    if not token:
        p.error("put COPILOT_RELAY_TOKEN in .env first")
    if to.scheme != "https" and not (to.scheme == "http" and private(to.hostname or "")):
        p.error("--to must start with https://, unless the dashboard is on your own network")

    url, clock, last = f"{args.to.rstrip('/')}/api/live/{args.online or args.home}", Clock(), None
    try:
        while True:
            try:
                with Store(home_db(f"{args.home}.live", args.data_dir)) as store:
                    readings = newest(store, clock)
                if readings:
                    send(url, token, readings)
                says = f"sending {len(readings)} readings" if readings else "no live readings on this machine yet"
            except urllib.error.HTTPError as e:
                says = f"the dashboard refused: {e.code} {e.reason}"
            except OSError as e:
                says = f"no contact: {e}"
            if says != last:
                log.info(says)
                last = says
            time.sleep(args.every)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
