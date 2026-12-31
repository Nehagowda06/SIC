"""Did a camera's view change? Pure functions on arrays: no camera, no file, no model in here.

A still picture is the middle value of each point over about a minute, so whoever walks past is not in it. It is compared with
the pictures of the normal view through the values of a vision network for each spot of 14 x 14 points. Those stay much
the same when only the light changes, which plain differences of brightness do not (eval/camera.py).
"""

from __future__ import annotations

import numpy as np

from copilot.contracts.camera import Sight, Spot, ViewRule

GREY = np.array([0.114, 0.587, 0.299], dtype=np.float32)       # of blue, green, red


def still(frames: list[np.ndarray]) -> np.ndarray:
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def frozen(frames: list[np.ndarray]) -> bool:
    """A living camera has noise, so two pictures are never the same in every point."""
    return len(frames) > 2 and all(np.array_equal(frames[0], f) for f in frames[1:])


BLOCK = 16


def restless(frames: list[np.ndarray], picture: np.ndarray, rule: ViewRule) -> np.ndarray:
    """For each block of 16 x 16 points: did it differ from the still picture in several frames? Somebody who sits or stands there
    moves a little all the time, and a thing never does. Whoever walks past is in one or two frames only."""
    high, wide = (n // BLOCK * BLOCK for n in picture.shape[:2])
    blocks = lambda g: g[:high, :wide].reshape(high // BLOCK, BLOCK, wide // BLOCK, BLOCK)  # noqa: E731
    base = picture.astype(np.float32) @ GREY
    moved = [np.percentile(np.abs(blocks(f.astype(np.float32) @ GREY - base)), 90, axis=(1, 3)) > rule.moves for f in frames]
    return np.sum(moved, axis=0) >= rule.moves_in


def blank(picture: np.ndarray, high: int, wide: int) -> np.ndarray:
    """For each spot: is half of it plain white or plain black, because the light there is too much or too little for the camera?
    Nothing can be said about such a spot. A lamp that shines on a wall does this."""
    g = picture.astype(np.float32) @ GREY
    lost = np.pad(np.cumsum(np.cumsum((g >= 250) | (g <= 4), axis=0), axis=1), ((1, 0), (1, 0)))
    y, x = (np.linspace(0, n, m + 1).round().astype(int) for n, m in zip(g.shape, (high, wide)))
    held = lost[y[1:]][:, x[1:]] - lost[y[:-1]][:, x[1:]] - lost[y[1:]][:, x[:-1]] + lost[y[:-1]][:, x[:-1]]
    return held > 0.5 * np.outer(np.diff(y), np.diff(x))


def sharpness(picture: np.ndarray) -> float:
    g = picture.astype(np.float32) @ GREY
    return float(np.mean(np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])))


def _apart(now: np.ndarray, known: np.ndarray) -> np.ndarray:
    """1 minus the likeness of each spot with the same place in the known picture, or with one next to it: cameras shake a little."""
    high, wide = now.shape[:2]
    padded, best = np.pad(known, ((1, 1), (1, 1), (0, 0)), mode="edge"), np.full((high, wide), -1.0, dtype=np.float32)
    for i in range(3):
        for j in range(3):
            best = np.maximum(best, np.einsum("ijk,ijk->ij", now, padded[i:i + high, j:j + wide]))
    return 1 - best


def _smooth(x: np.ndarray) -> np.ndarray:
    p = np.pad(x, 1, mode="edge")
    return sum(p[i:i + x.shape[0], j:j + x.shape[1]] for i in range(3) for j in range(3)) / 9


def difference(now: np.ndarray, known: list[np.ndarray]) -> np.ndarray:
    """For each spot how different it looks from every known picture. `now` and `known` hold vectors of length 1. Looked at both
    ways: a thing that is new is like nothing in the known picture, and one that is gone was there like nothing now.
    A vector of zeros is a spot that could not be seen (`blank`). It says nothing, so it is not a difference."""
    seen, out = now.any(axis=2), np.full(now.shape[:2], np.inf)
    for k in known:
        out = np.where(seen & k.any(axis=2), np.minimum(out, np.maximum(_apart(now, k), _apart(k, now))), out)
    return _smooth(np.where(np.isinf(out), 0, out))


def spots(diff: np.ndarray, rule: ViewRule) -> list[Spot]:
    """The changed places, largest difference first. What the whole picture changed, such as its light, is taken off."""
    over, (high, wide), out = diff - np.median(diff), diff.shape, []
    limit = rule.apart + rule.light * float(np.median(diff))         # shadows move with the light, and look like things
    left = over > limit
    # A spot counts from three quarters of the limit once one next to it is past it. So a thing is not cut into pieces.
    near = over > 0.75 * limit
    while left.any():
        y, x = np.unravel_index(np.argmax(np.where(left, over, -9)), over.shape)
        top, part, edge = float(over[y, x]), np.zeros_like(near), [(int(y), int(x))]
        part[y, x] = True
        while edge:
            a, b = edge.pop()
            for i, j in ((a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)):
                if 0 <= i < high and 0 <= j < wide and near[i, j] and not part[i, j]:
                    part[i, j] = True
                    edge.append((i, j))
        rows, cols = np.where(part.any(axis=1))[0], np.where(part.any(axis=0))[0]
        out.append(Spot(x=cols[0] / wide, y=rows[0] / high, width=(cols[-1] + 1 - cols[0]) / wide, height=(rows[-1] + 1 - rows[0]) / high, apart=round(top, 3)))
        left &= ~part
        near &= ~part
    return out


def sight(picture: np.ndarray, known_sharpness: float | None, diff: np.ndarray | None, rule: ViewRule) -> Sight:
    """Can the camera see its place at all? In this order, because a dark picture is also flat, and a flat one also blurred."""
    g = picture.astype(np.float32) @ GREY
    if g.mean() < rule.dark:
        return "dark"
    if g.std() < rule.flat:
        return "covered"
    if known_sharpness and sharpness(picture) < rule.blurred * known_sharpness:
        return "blurred"
    if diff is not None and float((diff > rule.strange).mean()) > rule.everywhere:
        return "other_view"
    return "fine"


def same_place(a: Spot, b: Spot) -> bool:
    """The two boxes share at least a third of the smaller one."""
    w = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    h = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    return w > 0 and h > 0 and w * h >= min(a.width * a.height, b.width * b.height) / 3


__all__ = ["blank", "difference", "frozen", "restless", "same_place", "sharpness", "sight", "spots", "still"]
