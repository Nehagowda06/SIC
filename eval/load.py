"""How many homes one computer carries, and how soon a gas alert in one home shows on the dashboard.

  python -m eval.load 3 10 25

Starts the real processes: one edge process for each home, and one web server. Writes results/load.json, which
`python -m eval.run` puts into the KPI list. It takes a few minutes and needs about 50 MB of memory for each home.
"""

from __future__ import annotations

import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import date
from http.cookiejar import CookieJar
from pathlib import Path

import yaml

from copilot.policy import config_dir
from copilot.store import ApiStore, home_db

from .more import percentile

PORT, CODE = 8099, "load-test"
KINDS = ("inventory.sim-flat.yaml", "inventory.sim-studio.yaml", "inventory.sim-family.yaml")


def one_size(n: int, alerts: int = 8) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        config = folder / "config"
        config.mkdir()
        for f in config_dir().glob("*.yaml"):
            (config / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        homes = {f"home-{i}": {"label": f"Home {i}", "inventory": KINDS[i % 3]} for i in range(1, n + 1)}
        (config / "homes.yaml").write_text(yaml.safe_dump({"name": "Load test", "homes": homes}), encoding="utf-8")
        env = {**os.environ, "COPILOT_CONFIG_DIR": str(config), "COPILOT_PASSCODE": CODE, "COPILOT_PROVIDER": "template", "COPILOT_HISTORY_URL": ""}
        quiet = dict(env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run = lambda *a: subprocess.Popen([sys.executable, "-m", *a, "--data-dir", str(folder / "data")], **quiet)  # noqa: E731
        procs = [subprocess.Popen([sys.executable, "-m", "copilot.edge", "--home", h, "--data-dir", str(folder / "data"), "run"], **quiet) for h in homes]
        procs.append(run("copilot.api", "--homes", "--port", str(PORT)))
        web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        def get(path: str):
            started = time.perf_counter()
            with web.open(f"http://127.0.0.1:{PORT}{path}", timeout=30) as r:
                return json.load(r), (time.perf_counter() - started) * 1000
        problem = None
        try:
            for _ in range(120):
                time.sleep(1)
                try:
                    web.open(urllib.request.Request(f"http://127.0.0.1:{PORT}/api/session", json.dumps({"passcode": CODE}).encode(),
                                                    {"content-type": "application/json"}), timeout=5)
                    if all(h["gas"] == "watching" for h in get("/api/building")[0]["homes"]):
                        break
                except OSError as e:
                    problem = e
                    continue
            else:
                raise RuntimeError(f"{n} homes did not start within two minutes: {problem}")
            time.sleep(25)                    # starting is over, and every home has settled
            replies = [get("/api/building")[1] for _ in range(20)]
            shown, elsewhere, had_one = [], 0, set()
            seen: dict[str, float] = {}

            def watch() -> None:            # what an open dashboard gets
                try:
                    with web.open(f"http://127.0.0.1:{PORT}/api/stream?home=home-1", timeout=30) as stream:
                        for line in stream:
                            if line.startswith(b"data:"):
                                for h in json.loads(line[5:])["building"]["homes"]:
                                    if any(a["active"] for a in h["alerts"]):
                                        seen.setdefault(h["home_id"], time.monotonic())
                except OSError:
                    pass
            threading.Thread(target=watch, daemon=True).start()
            time.sleep(3)
            for home in random.Random(1).sample(sorted(homes), min(n, alerts)):
                with ApiStore(home_db(home, folder / "data")) as store:
                    channel = store.db.execute("SELECT channel_id FROM observations WHERE channel_id LIKE '%.gas' LIMIT 1").fetchone()[0]
                    store.add_injection(channel, "step", 0.35, 6)
                    while not any(a.kind == "GAS_RESPONSE_ELEVATED" for a in store.alerts(5)):
                        time.sleep(0.005)
                    at = time.monotonic()
                    while home not in seen:
                        if time.monotonic() - at > 20:
                            raise RuntimeError(f"the alert of {home} never showed")
                        time.sleep(0.002)
                    shown.append(max(0.0, seen[home] - at) * 1000)
                    had_one.add(home)
                    time.sleep(1.5)
                    elsewhere += len(set(seen) - had_one)
            return {"homes": n, "alerts": len(shown), "dashboard_reply_ms": {"median": round(percentile(replies, .5)), "p95": round(percentile(replies, .95))},
                    "alert_to_dashboard_ms": {"median": round(percentile(shown, .5)), "max": round(max(shown))}, "alerts_in_the_wrong_home": elsewhere}
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                p.wait(timeout=20)


def main() -> int:
    sizes = [int(x) for x in sys.argv[1:]] or [3, 10, 25]
    out = []
    for n in sizes:
        out.append(one_size(n))
        print(out[-1])
    Path("results").mkdir(exist_ok=True)
    Path("results/load.json").write_text(json.dumps({"date": date.today().isoformat(), "computer": platform.processor(), "sizes": out}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
