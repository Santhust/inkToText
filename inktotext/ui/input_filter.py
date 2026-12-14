"""One Euro input filter for pen positions. Pure Python (no Qt).

Filters x and y of incoming Points; pressure and timestamp pass through
unchanged. One Euro (Casiez et al.) smooths slow jitter strongly but
follows fast movement closely, so it adds minimal lag where it matters.
"""
from __future__ import annotations

import math

from inktotext.model.types import Point


def _alpha(cutoff_hz: float, dt: float) -> float:
    tau = 1.0 / (2.0 * math.pi * cutoff_hz)
    return 1.0 / (1.0 + tau / dt)


class _OneEuro1D:
    def __init__(self, min_cutoff: float, beta: float, d_cutoff: float) -> None:
        self._min_cutoff, self._beta, self._d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self) -> None:
        self._x_prev: float | None = None
        self._dx_prev = 0.0
        self._t_prev: float | None = None
        self._dt_prev = 1e-3

    def filter(self, x: float, t: float) -> float:
        if self._x_prev is None or self._t_prev is None:
            self._x_prev, self._t_prev = x, t
            return x
        dt = t - self._t_prev
        if dt <= 0:
            dt = self._dt_prev
        self._dt_prev = dt
        self._t_prev = t
        dx_raw = (x - self._x_prev) / dt
        a_d = _alpha(self._d_cutoff, dt)
        dx = a_d * dx_raw + (1.0 - a_d) * self._dx_prev
        self._dx_prev = dx
        cutoff = self._min_cutoff + self._beta * abs(dx)
        a = _alpha(cutoff, dt)
        self._x_prev = a * x + (1.0 - a) * self._x_prev
        return self._x_prev


class OneEuroFilter2D:
    """One independent One Euro filter per axis; call reset() per stroke."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.007,
                 d_cutoff: float = 1.0) -> None:
        params = (min_cutoff, beta, d_cutoff)
        self._fx = _OneEuro1D(*params)
        self._fy = _OneEuro1D(*params)

    def reset(self) -> None:
        self._fx.reset()
        self._fy.reset()

    def filter(self, point: Point) -> Point:
        t = point.timestamp / 1000.0  # event timestamps are milliseconds
        return Point(
            x=self._fx.filter(point.x, t),
            y=self._fy.filter(point.y, t),
            pressure=point.pressure,
            timestamp=point.timestamp,
        )

    def flush(self, last_raw: Point) -> Point:
        """End-of-stroke: return the final raw point exactly (the filtered
        value always lags it, which clips stroke tails) and reset state."""
        self.reset()
        return last_raw


class EMAFilter2D:
    """Exponential moving average per axis. Simpler and lower-lag than One
    Euro; `alpha` is the weight given to each new raw sample (1.0 = off)."""

    def __init__(self, alpha: float = 0.35) -> None:
        self._alpha = min(1.0, max(0.0, float(alpha)))
        self.reset()

    def reset(self) -> None:
        self._prev: Point | None = None

    def filter(self, point: Point) -> Point:
        if self._prev is None:
            self._prev = point
            return point
        a = self._alpha
        filtered = Point(
            x=a * point.x + (1 - a) * self._prev.x,
            y=a * point.y + (1 - a) * self._prev.y,
            pressure=point.pressure,
            timestamp=point.timestamp,
        )
        self._prev = filtered
        return filtered

    def flush(self, last_raw: Point) -> Point:
        self.reset()
        return last_raw


class PassthroughFilter:
    """Drop-in replacement used when the input filter is turned off."""

    def reset(self) -> None:
        pass

    def filter(self, point: Point) -> Point:
        return point

    def flush(self, last_raw: Point) -> Point:
        return last_raw
