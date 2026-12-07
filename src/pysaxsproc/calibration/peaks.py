"""Locating calibrant ring peaks on the image.

Port of MATLAB ``fitSliceGauss.m`` plus the peak-gathering loop of
detQCalib's ``refinePeaks``.  For every azimuth of a predicted ring, a short
radial slice is sampled across the search band and a Gaussian on a constant
background is fitted to it; slices whose fit is poor, whose peak falls
outside the band, or that touch a masked pixel are discarded.

All coordinates are 1-based (see :mod:`pysaxsproc.calibration.tilt`).
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
from scipy.optimize import OptimizeWarning, curve_fit

from .tilt import TiltGeometry, ring_trace

#: detQCalib's ``fitR`` default: minimum correlation coefficient for a slice.
DEFAULT_MIN_R = 0.9

#: detQCalib's ``refinePeaks`` uses 180 azimuths per ring (display uses 360).
DEFAULT_SEARCH_POINTS = 180

#: ``fitSliceGauss`` silently replaces a band narrower than 4 px with 20 px.
MIN_BAND_WIDTH = 4
FALLBACK_BAND_WIDTH = 20


def _gaussian(x, amplitude, centre, sigma, background):
    return amplitude * np.exp(-((x - centre) ** 2) / (2.0 * sigma ** 2)) + background


def _matlab_round(values: np.ndarray) -> np.ndarray:
    """MATLAB ``round``: halves go away from zero.  numpy rounds them to even."""
    return np.sign(values) * np.floor(np.abs(values) + 0.5)


def fit_slice(
    image: np.ndarray,
    start,
    end,
    band_width: float,
    min_r: float = DEFAULT_MIN_R,
    mask: np.ndarray | None = None,
) -> tuple[float, float] | None:
    """Fit one radial slice; return the peak's 1-based ``(x, y)`` or None.

    ``start``/``end`` are the inner and outer band points.  Follows
    ``fitSliceGauss.m``:

    * The endpoints are rounded, then ``int(band_width)`` samples are taken
      along the line between them, each rounded to the nearest pixel.
    * Any sample on a pixel where ``mask == 0`` rejects the slice
      (``checkInMask.m``).
    * ``a·exp(-(i-x0)²/2s²) + b`` is fitted against sample index
      ``i = 1..n``, starting from ``x0 = n/2`` and ``s = 5``.
    * Accepted when the fit's correlation coefficient exceeds ``min_r`` and
      the peak lies inside the slice.

    Differences from MATLAB, all deliberate:

    * **Shape guard.**  A slice is also rejected unless the amplitude is
      positive, the width ``s`` is under half the slice, and the centre is
      within the sampled range ``1..n`` (MATLAB allowed ``0..n``).  When the
      predicted ring is further off than half the band, MATLAB's test
      happily accepts a Gaussian fitted to the tail of the real ring, with
      its centre parked at the band edge -- and the geometry fit then walks
      *away* from the truth.  On a synthetic 15°-yaw WAXS pattern started
      11-15 px off, the guard turned a fit that drifted to 28 px / 4 % error
      into one that converged to 0.01 px / 0.001 % in two refine passes;
      where the start was already good the results were identical.

    * Bounds are inclusive (``1 <= x <= columns``).  MATLAB required
      ``x < columns``, quietly refusing slices that touch the last column.
    * The background starts at the slice minimum and the amplitude at
      ``max − min``.  MATLAB started ``a`` at the maximum and left ``b`` at
      ezfit's default of 1, which only worked because counts are large.
    * The correlation coefficient is ``sqrt(R²)`` of the fit.  ezfit's
      ``f.r`` is documented as the correlation coefficient; its exact
      formula is not visible from the MATLAB source.
    * The peak is placed on the straight line between the rounded endpoints.
      MATLAB regressed the *rounded* sample coordinates on the index, which
      is the same line up to sub-pixel jitter.
    """
    if band_width < MIN_BAND_WIDTH:
        band_width = FALLBACK_BAND_WIDTH
    n = int(band_width)
    rows, columns = image.shape

    x_start, y_start = _matlab_round(np.asarray(start, dtype=float))
    x_end, y_end = _matlab_round(np.asarray(end, dtype=float))
    if not np.all(np.isfinite([x_start, y_start, x_end, y_end])):
        return None
    if min(x_start, x_end) < 1 or max(x_start, x_end) > columns:
        return None
    if min(y_start, y_end) < 1 or max(y_start, y_end) > rows:
        return None

    xs = _matlab_round(np.linspace(x_start, x_end, n)).astype(int) - 1
    ys = _matlab_round(np.linspace(y_start, y_end, n)).astype(int) - 1
    if mask is not None and mask.shape == image.shape and np.any(mask[ys, xs] == 0):
        return None

    profile = np.asarray(image[ys, xs], dtype=float)
    if not np.all(np.isfinite(profile)):
        return None
    index = np.arange(1, n + 1, dtype=float)
    guess = (profile.max() - profile.min(), 0.5 * n, 5.0, profile.min())
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", OptimizeWarning)
            params, _ = curve_fit(_gaussian, index, profile, p0=guess, maxfev=2000)
    except (RuntimeError, ValueError):
        return None

    amplitude, centre, sigma = params[0], params[1], abs(params[2])
    # The shape guard -- see the docstring.  Rejects fits to the *tail* of a
    # ring lying just outside the band, which otherwise pass the r test with
    # a centre pinned at the band edge.
    if not (amplitude > 0 and 0 < sigma < 0.5 * n and 1.0 <= centre <= n):
        return None
    residual = profile - _gaussian(index, *params)
    total = np.sum((profile - profile.mean()) ** 2)
    if total <= 0:
        return None
    r_squared = 1.0 - np.sum(residual ** 2) / total
    r = np.sqrt(max(r_squared, 0.0))
    if not r > min_r:
        return None

    fraction = (centre - 1.0) / (n - 1.0) if n > 1 else 0.0
    return (
        float(x_start + fraction * (x_end - x_start)),
        float(y_start + fraction * (y_end - y_start)),
    )


@dataclass
class RingPeaks:
    """Peak positions found on one calibrant ring: ``points`` is ``(n, 2)``."""

    q: float
    points: np.ndarray

    @property
    def count(self) -> int:
        return len(self.points)


def find_ring_peaks(
    image: np.ndarray,
    geometry: TiltGeometry,
    q_values,
    band_width: float,
    min_r: float = DEFAULT_MIN_R,
    mask: np.ndarray | None = None,
    n_points: int = DEFAULT_SEARCH_POINTS,
) -> list[RingPeaks]:
    """Search every ring in ``q_values`` and collect the accepted peaks.

    Rings with no accepted peak are omitted, as detQCalib does, so the
    result can be shorter than ``q_values``.
    """
    found: list[RingPeaks] = []
    for q in q_values:
        trace = ring_trace(q, geometry, n_points=n_points, band_width=band_width)
        points = []
        for start, end in zip(trace.inner, trace.outer):
            peak = fit_slice(image, start, end, band_width, min_r, mask)
            if peak is not None:
                points.append(peak)
        if points:
            found.append(RingPeaks(q=float(q), points=np.array(points)))
    return found
