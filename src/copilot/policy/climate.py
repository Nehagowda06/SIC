"""Temperature and humidity formulas. Pure functions."""

from __future__ import annotations

import math


def dew_point_c(temp_c: float, rh_pct: float) -> float | None:
    """Magnus formula. None when humidity is zero, where it has no answer."""
    if rh_pct <= 0:
        return None
    a, b = 17.62, 243.12
    g = math.log(rh_pct / 100) + a * temp_c / (b + temp_c)
    return b * g / (a - g)


def heat_index_c(temp_c: float, rh_pct: float) -> float:
    """US National Weather Service method.

    The simple formula comes first. The full Rothfusz regression, with its two
    adjustments, applies only when the simple result averages 80 °F or more.
    https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml
    """
    t = temp_c * 9 / 5 + 32
    r = rh_pct
    hi = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + r * 0.094)
    if (hi + t) / 2 < 80:
        return ((hi + t) / 2 - 32) * 5 / 9
    hi = (
        -42.379 + 2.04901523 * t + 10.14333127 * r - 0.22475541 * t * r
        - 6.83783e-3 * t * t - 5.481717e-2 * r * r + 1.22874e-3 * t * t * r
        + 8.5282e-4 * t * r * r - 1.99e-6 * t * t * r * r
    )
    if r < 13 and 80 <= t <= 112:
        hi -= ((13 - r) / 4) * math.sqrt((17 - abs(t - 95)) / 17)
    elif r > 85 and 80 <= t <= 87:
        hi += ((r - 85) / 10) * ((87 - t) / 5)
    return (hi - 32) * 5 / 9


def derived_climate(values: dict[str, float]) -> dict[str, float]:
    """Add dew point and heat index when both inputs are present."""
    out: dict[str, float] = {}
    t, r = values.get("air_temperature"), values.get("relative_humidity")
    if t is not None and r is not None:
        out["heat_index"] = heat_index_c(t, r)
        dp = dew_point_c(t, r)
        if dp is not None:
            out["dew_point"] = dp
    return out
