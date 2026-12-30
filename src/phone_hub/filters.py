"""Lightweight One Euro Filter for 2D/3D hand landmarks (pure stdlib)."""
from math import isfinite, pi


def _alpha(cutoff: float, dt: float) -> float:
    tau = 1.0 / (2.0 * pi * max(cutoff, 1e-4))
    return 1.0 / (1.0 + tau / dt)


class OneEuroScalar:
    """Adaptive low-pass filter: strong jitter damping at rest, low lag on fast motion."""

    __slots__ = ("min_cutoff", "beta", "d_cutoff", "_x", "_dx", "_t")

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.8, d_cutoff: float = 1.0):
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self.reset()

    def reset(self) -> None:
        self._x = None
        self._dx = 0.0
        self._t = None

    def filter(self, value: float, now: float) -> float:
        v = float(value)
        t = float(now)
        if not isfinite(v) or not isfinite(t):
            self.reset()
            return v
        if self._t is None or t < self._t or (t - self._t) > 0.25:
            self._x = v
            self._dx = 0.0
            self._t = t
            return v
        dt = t - self._t
        if dt <= 0.0:
            return self._x
        dx = (v - self._x) / dt
        a_d = _alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = _alpha(cutoff, dt)
        x_hat = a * v + (1.0 - a) * self._x
        self._x = x_hat
        self._dx = dx_hat
        self._t = t
        return x_hat


class LandmarkFilter:
    """Per-landmark One Euro Filter preserving extra fields (e.g. confidence)."""

    __slots__ = ("count", "dims", "min_cutoff", "beta", "d_cutoff", "_filters", "_last_t")

    def __init__(
        self,
        count: int = 21,
        dims: int = 2,
        min_cutoff: float = 1.2,
        beta: float = 0.8,
        d_cutoff: float = 1.0,
    ):
        self.count = int(count)
        self.dims = int(dims)
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._filters = [
            [OneEuroScalar(self.min_cutoff, self.beta, self.d_cutoff) for _ in range(self.dims)]
            for _ in range(self.count)
        ]
        self._last_t = None

    def reset(self) -> None:
        for axes in self._filters:
            for flt in axes:
                flt.reset()
        self._last_t = None

    def filter(self, points, now: float):
        if points is None or len(points) != self.count:
            self.reset()
            return points
        t = float(now)
        if not isfinite(t) or (
            self._last_t is not None and (t < self._last_t or (t - self._last_t) > 0.25)
        ):
            self.reset()
            if not isfinite(t):
                return points
        out = []
        dims = self.dims
        for idx, pt in enumerate(points):
            axes = self._filters[idx]
            if len(pt) < dims:
                for flt in axes:
                    flt.reset()
                out.append(pt)
                continue
            extra = tuple(pt[dims:])
            if (extra and extra[0] <= 0) or any(not isfinite(float(pt[k])) for k in range(dims)):
                for flt in axes:
                    flt.reset()
                out.append(tuple(pt))
                continue
            smoothed = tuple(axes[k].filter(pt[k], t) for k in range(dims))
            out.append(smoothed + extra if extra else smoothed)
        self._last_t = t
        return out
