"""The models behind the cameras, all on machines of our own. No picture leaves the building's network.

    python -m copilot.api.eyes get      download the two models once, into data/models/vision

- `view` (DINOv2, Apache-2.0) turns a picture into values for each spot, which stay much the same when only the light changes.
- `things` (YOLOX, Apache-2.0) is the picture model. It finds people and 79 kinds of things. About people we ask it one question:
  is anybody there? It cannot tell who. About a thing it may only pick from the list in config/cameras.yaml.
  Three sizes of a language model that looks at pictures were right less often, and at least 50 times slower (UPGRADE.md).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from copilot.contracts.camera import CameraRules, Spot
from copilot.quality import view as look

WIDE, HIGH, STEP = 504, 378, 14          # the size that the view network looks at, and one spot of it
MEAN, SPREAD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)
SIDE = 640                               # of the people network
HUB = "https://huggingface.co/"
FILES = {
    "view.onnx": (HUB + "onnx-community/dinov2-small/resolve/main/onnx/model.onnx", "f22797eabf810a75e41de68d378541ebea372122b25c4ce3ef25ff618250c20a"),
    "things.onnx": ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx", "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),
}


def eye_folder() -> Path:
    return Path(os.environ.get("COPILOT_EYES") or "data/models/vision")


def ready(folder: Path) -> bool:
    return importlib.util.find_spec("cv2") is not None and all((folder / f).is_file() for f in FILES)


@dataclass(frozen=True)
class Named:
    thing: str                           # a key of `things`
    way: Literal["new", "gone"]
    sure: float                          # what the picture model gives it. Not a measured chance


class Eyes:
    """One picture at a time, for all cameras: the networks are not made for several at once."""

    def __init__(self, folder: Path):
        import cv2
        self._cv2, self._one = cv2, threading.Lock()
        self._view, self._things = (cv2.dnn.readNetFromONNX(str(folder / f)) for f in FILES)
        grid = [np.stack(np.meshgrid(np.arange(SIDE // s), np.arange(SIDE // s)), -1).reshape(-1, 2) for s in (8, 16, 32)]
        self._grid = np.concatenate(grid).astype(np.float32)
        self._stride = np.concatenate([np.full((len(g), 1), s, np.float32) for g, s in zip(grid, (8, 16, 32))])

    def _spots(self, part: np.ndarray) -> np.ndarray:
        with self._one:
            self._view.setInput(((part - MEAN) / SPREAD).transpose(2, 0, 1)[None])
            v = self._view.forward()[0, 1:]
        return (v / np.linalg.norm(v, axis=1, keepdims=True)).reshape(HIGH // STEP, WIDE // STEP, -1)

    def values(self, picture: np.ndarray) -> np.ndarray:
        """For each spot a vector of length 1. The picture is looked at in four parts, because small things get lost in the whole.
        The parts overlap by four spots, so each one also knows what is next to it."""
        cv2, high, wide = self._cv2, 2 * HIGH - 4 * STEP, 2 * WIDE - 4 * STEP
        small = cv2.resize(picture, (wide, high), interpolation=cv2.INTER_AREA if picture.shape[1] > wide else cv2.INTER_CUBIC)
        x, rows = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255, []
        h, w = HIGH // STEP - 2, WIDE // STEP - 2
        for y, own_y in ((0, slice(0, h)), (high - HIGH, slice(-h, None))):
            rows.append(np.concatenate([self._spots(x[y:y + HIGH, a:a + WIDE])[own_y, own_x] for a, own_x in ((0, slice(0, w)), (wide - WIDE, slice(-w, None)))], axis=1))
        out = np.concatenate(rows, axis=0)
        out[look.blank(small, *out.shape[:2])] = 0            # white or black: nothing to compare there
        return out

    def _look(self, part: np.ndarray) -> tuple[np.ndarray, float]:
        """All that the picture model found in a part, and how much the part was made larger."""
        cv2, (high, wide) = self._cv2, part.shape[:2]
        r, page = min(SIDE / wide, SIDE / high), np.full((SIDE, SIDE, 3), 114, np.uint8)
        page[:round(high * r), :round(wide * r)] = cv2.resize(part, (round(wide * r), round(high * r)), interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_CUBIC)
        with self._one:
            self._things.setInput(page[..., ::-1].astype(np.float32).transpose(2, 0, 1)[None])
            return self._things.forward()[0], r

    def people(self, picture: np.ndarray, sure: float) -> list[Spot]:
        """Where somebody may be. Looks at the whole picture and at four parts of it, because people far away are small."""
        (high, wide), out = picture.shape[:2], []
        h, w = round(high / 1.7), round(wide / 1.7)
        for y, x, ph, pw in ((0, 0, high, wide), *((y, x, h, w) for y in (0, high - h) for x in (0, wide - w))):
            found, r = self._look(picture[y:y + ph, x:x + pw])
            score = found[:, 4] * found[:, 5]
            keep = score > sure
            middle, size = (found[keep, :2] + self._grid[keep]) * self._stride[keep] / r, np.exp(found[keep, 2:4]) * self._stride[keep] / r
            for (a, b), (c, d), s in zip(middle, size, score[keep]):
                out.append(Spot(x=float((x + a - c / 2) / wide), y=float((y + b - d / 2) / high), width=float(c / wide), height=float(d / high), apart=float(s)))
        return out


    def name(self, before: np.ndarray, after: np.ndarray, rules: CameraRules) -> Named | None:
        """What is new or missing between two cut-out squares, or None when the picture model is not sure enough. It gets both pictures
        with a grey border, and only what lies in the middle counts."""
        side, edge = SIDE // 4 * 3, SIDE // 8
        kinds = {n: k for k, t in rules.things.items() for n in t.classes}
        seen = []
        for picture in (before, after):
            page = np.full((SIDE, SIDE, 3), 114, np.uint8)
            page[edge:edge + side, edge:edge + side] = self._cv2.resize(picture, (side, side), interpolation=self._cv2.INTER_CUBIC)
            found, _ = self._look(page)
            middle = (found[:, :2] + self._grid) * self._stride
            near = (np.abs(middle - SIDE / 2) < SIDE * 0.235).all(axis=1)
            score, best = (found[near, 4:5] * found[near, 5:]).max(axis=0), dict.fromkeys(rules.things, 0.0)
            for n, s in enumerate(score):
                if n > 0:                # 0 is a person, and never a thing
                    best[kinds.get(n, "other")] = max(best[kinds.get(n, "other")], float(s))
            seen.append(best)
        more = {k: seen[1][k] - seen[0][k] for k in rules.things}
        thing = max(more, key=lambda k: abs(more[k]))
        return Named(thing, "new" if more[thing] > 0 else "gone", abs(more[thing])) if abs(more[thing]) > rules.view.named else None


def _download(folder: Path, files: dict[str, tuple[str, str]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, checksum) in files.items():
        path, part = folder / name, folder / f"{name}.part"
        if path.is_file():
            print(f"{name}: is there already")
            continue
        print(f"{name}: downloading from {re.sub(r'^https://([^/]+)/.*', r'\1', url)}")
        seen = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as f:
            while chunk := r.read(1 << 20):
                seen.update(chunk)
                f.write(chunk)
        if seen.hexdigest() != checksum:
            part.unlink()
            raise SystemExit(f"{name}: the file is not the one we tested, so it was deleted.")
        part.replace(path)


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m copilot.api.eyes")
    p.add_argument("what", choices=["get"])
    p.parse_args()
    _download(eye_folder(), FILES)
    print(f"Ready in {eye_folder()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

__all__ = ["Eyes", "Named", "eye_folder", "ready"]
