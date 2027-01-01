"""Does a machine sound different than usual? Pure functions on arrays: no microphone, no file in here.

Of each recording only its steady sound is used: for 64 bands of tones, the level that the quietest tenth of the time stays
under. A voice or a slammed door comes and goes, so it is hardly in it, and no word can be got back from 64 numbers.
The newest recordings together are compared with the known ones of the same machine: how far from their middle, in units of
how much they differ among themselves (Mahalanobis distance). On trial fans this did better than a large network for
sounds (eval/sound.py). So did the plain mean of the newest recordings against a mean without the extreme ones.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from copilot.contracts.sound import Hearing, SoundChange, SoundRule

BANDS, LOW_HZ, HIGH_HZ, MIN_RATE = 64, 50, 7800, 16000
FOLDS = 5


def _mel(f):
    return 2595 * np.log10(1 + np.asarray(f) / 700)


def _edges(n: int) -> np.ndarray:
    return 700 * (10 ** (np.linspace(_mel(LOW_HZ), _mel(HIGH_HZ), n + 2) / 2595) - 1)


CENTRES = _edges(2 * BANDS)[1:-1].reshape(BANDS, 2).mean(axis=1)       # Hz


def _bands(rate: int, size: int) -> np.ndarray:
    """128 overlapping bands, narrow for low tones and wide for high ones, as the ear has them."""
    e, k = _edges(2 * BANDS), np.fft.rfftfreq(size, 1 / rate)
    w = np.clip(np.minimum((k - e[:-2, None]) / np.diff(e)[:-1, None], (e[2:, None] - k) / np.diff(e)[1:, None]), 0, None)
    for i in np.flatnonzero(w.sum(axis=1) == 0):
        w[i, np.argmin(np.abs(k - e[i + 1]))] = 1
    return w / w.sum(axis=1, keepdims=True)


def sketch(x: np.ndarray, rate: int) -> np.ndarray:
    """The steady sound of a recording (-1 to 1): a level in dB for each of 64 bands."""
    if rate < MIN_RATE:
        raise ValueError(f"the microphone must take at least {MIN_RATE} values a second")
    size = round(0.064 * rate)
    frames = np.lib.stride_tricks.sliding_window_view(x, size)[::size // 2] * np.hanning(size)
    # Scaled so that a microphone with more values a second gives the same levels.
    power = np.abs(np.fft.rfft(frames)) ** 2 * (1024 / size) ** 2
    levels = np.percentile(10 * np.log10(power @ _bands(rate, size).T + 1e-9), 10, axis=0)
    return levels.reshape(BANDS, 2).mean(axis=1).astype(np.float32)


def hearing(x: np.ndarray) -> Hearing:
    if len(x) == 0 or float(np.std(x)) < 2e-5:       # not even noise: unplugged, or switched off in the system
        return "nothing"
    return "too_loud" if float(np.mean(np.abs(x) >= 0.999)) > 0.01 else "fine"


def level(s: np.ndarray) -> np.ndarray:
    """Loudness of one or many sketches, in dB. Only good for comparing with the same microphone."""
    return 10 * np.log10(np.mean(10 ** (np.asarray(s, dtype=float) / 10), axis=-1))


def runs_above(s: np.ndarray, rule: SoundRule) -> float | None:
    """A machine that starts and stops gives two groups of levels with a gap between. Returns the middle of that gap."""
    v = np.sort(level(s))
    a, b = len(v) // 10, len(v) - len(v) // 10
    if b - a < 3:
        return None
    gaps = np.diff(v[a:b])
    i = int(np.argmax(gaps))
    return float(v[a + i] + gaps[i] / 2) if gaps[i] >= rule.stands else None


@dataclass
class Usual:
    """What is known about one machine."""

    middle: np.ndarray
    weigh: np.ndarray                    # inverse of the spread
    limit: float
    low: np.ndarray                      # for the picture: where nine in ten of the known recordings are
    high: np.ndarray

    def far(self, s: np.ndarray) -> float:
        return _far(self.middle, self.weigh, s)


def _far(middle: np.ndarray, weigh: np.ndarray, s: np.ndarray) -> float:
    d = s - middle
    return float(np.sqrt(d @ weigh @ d / len(d)))


def _spread(known: np.ndarray, shrink: float) -> tuple[np.ndarray, np.ndarray]:
    c = np.cov(known, rowvar=False)
    c = (1 - shrink) * c + (shrink * np.trace(c) / len(c) + 1e-6) * np.eye(len(c))
    return known.mean(axis=0), np.linalg.inv(c)


def learn(known: np.ndarray, rule: SoundRule) -> Usual:
    """`known` in the order of time. The limit is what its own stretches reach when the rest does not know them."""
    known = np.asarray(known, dtype=float)
    reach = []
    for part in np.array_split(np.arange(len(known)), FOLDS):
        middle, weigh = _spread(np.delete(known, part, axis=0), rule.shrink)
        n = min(rule.together, len(part))
        reach += [_far(middle, weigh, known[part[i:i + n]].mean(axis=0)) for i in range(0, len(part) - n + 1, max(1, n // 6))]
    low, high = np.percentile(known, [5, 95], axis=0)
    return Usual(*_spread(known, rule.shrink), rule.over * max(reach), low, high)


def compare(newest: np.ndarray, usual: Usual, rule: SoundRule) -> SoundChange:
    now = np.asarray(newest, dtype=float).mean(axis=0)
    d = now - usual.middle
    parts = {"low": d[CENTRES < 300], "middle": d[(CENTRES >= 300) & (CENTRES < 2000)], "high": d[CENTRES >= 2000]}
    where = max(parts, key=lambda k: abs(float(parts[k].mean())))
    around = np.array([np.median(np.delete(d[max(0, i - 4):i + 5], min(i, 4))) for i in range(BANDS)])
    i = int(np.argmax(d - around))
    return SoundChange(times=usual.far(now) / usual.limit, louder_db=float(level(now) - level(usual.middle)), where=where,
                       where_db=float(parts[where].mean()), tone_hz=int(CENTRES[i].round()) if (d - around)[i] >= rule.tone else None)


__all__ = ["BANDS", "CENTRES", "Usual", "compare", "hearing", "learn", "level", "runs_above", "sketch"]
