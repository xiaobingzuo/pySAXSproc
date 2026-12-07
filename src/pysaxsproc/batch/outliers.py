"""Outlier shots and radiation-damage trend before averaging.

**Two passes** (both methods, only ``q1 <= q <= q2`` is looked at):

1. *Severe outliers*: every shot is scored against all the others and those
   beyond ``n_severe`` robust sigmas (default 6) are removed.
2. *Minor outliers*: the reference curve and the spread are recomputed from
   the remaining shots only, and shots beyond ``n_mad`` robust sigmas
   (default 4) are removed too.

The second pass matters because a few gross outliers (e.g. a half-exposed
last shot) shift the reference and widen the spread, so shots that are only
slightly off would otherwise pass.  The spread is always robust (1.4826 ·
MAD): an ordinary standard deviation in pass 2 was tried and fails on real
data, because a *group* of moderate outliers (the last few shots as the sample
runs out) inflates it and hides itself.  Pass 2 is not repeated: iterating
the robust rule keeps shrinking the spread and peels off good shots.

Methods:

``"chi2"`` (default) -- *scale and shape against the median curve*.
    The reference for each shot is the point-wise median of the *other*
    shots (of the reference set).  Each shot is compared with it in two ways:

    * its **scale** -- the weighted least-squares factor s_k with
      I_k ≈ s_k · I_med (a bubble, a beam drop or a transmission change);
    * its **shape** -- the reduced χ² of (I_k - s_k · I_med) / σ_k, over the
      whole range and over the low-q part (``q < q_split``, where aggregation
      shows first), tested on log χ² because χ² is skewed.

    A shot is an outlier when its scale is beyond the threshold (spread at
    least ``min_scale_sigma``) or a shape log χ² is above it (spread at least
    the pure-noise √(2/N) for N points) **and** the χ² is at least
    ``min_ratio`` times the median.

``"biosaxs"`` -- *the three bioSAXSmatV4 metrics* (findCurveOutliers.m):
    y2 norm ``sqrt(Σ I²)`` (linear), each shot's median Chebyshev distance
    ``max|log I_k - log I_m|`` and median correlation (log scale) to the
    shots of the reference set.  Each metric gets the same robust rule
    (bioSAXSmat's ``outlierIndex`` is p-coded, so this rule is ours) -- the
    Chebyshev and correlation values must also be ``min_ratio`` times their
    median, as they cluster tightly; the outliers are the union, as in MATLAB.

Radiation damage (:func:`damage_trend`): the mean intensity at low q of the
good shots, normalised to its mean, against serial2.  A straight-line fit
gives the drift over the series and its significance ``n_sigma =
|slope| / σ_slope``.  Rising = aggregation, falling = break-down; 2–3σ
detectable, 3–5σ significant, ≥ 5σ severe (bioSAXSmat's classes; its
detectDamage is p-coded) -- provided the drift is at least ``MIN_DRIFT``
(1 %), so a statistically clear but negligible drift is not called damage.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..oned.curves import Curve

METHODS = {"chi2": "Robust χ² vs median curve", "biosaxs": "bioSAXSmat metrics (y2, Chebyshev, correlation)"}

#: Low-q / high-q boundary for the second χ² test (MATLAB's qSeg = 2 split at 0.1).
Q_SPLIT = 0.1
#: Upper q of the "I(low q)" used for the damage trend.
DAMAGE_Q_MAX = 0.03
#: A drift smaller than this (relative, over the series) is not called damage,
#: however significant statistically.
MIN_DRIFT = 0.01


@dataclass
class OutlierParams:
    method: str = "chi2"
    q1: float = 0.01
    q2: float = 0.5
    n_mad: float = 4.0          # pass 2 (minor outliers)
    n_severe: float = 6.0       # pass 1 (severe outliers)
    min_ratio: float = 1.2      # shape chi2 / Chebyshev / decorrelation must also be this x the median
    min_scale_sigma: float = 0.001   # chi2 only: floor of the scale spread (0.1 %)
    q_split: float = Q_SPLIT    # chi2 only

    def describe(self) -> str:
        text = (f"{METHODS.get(self.method, self.method)}; q {self.q1:g}–{self.q2:g} Å⁻¹; "
                f"two passes: severe beyond {self.n_severe:g}, then minor beyond {self.n_mad:g} "
                f"robust σ (1.4826·MAD) of the remaining shots")
        if self.method == "chi2":
            text += (f"; on the scale vs the median curve and on the shape χ² (also ≥ {self.min_ratio:g}× "
                     f"median; low q below {self.q_split:g} Å⁻¹)")
        return text


@dataclass
class OutlierResult:
    outliers: list[int]                     # indices into the shots (both passes)
    scores: dict[str, np.ndarray] = field(default_factory=dict)
    note: str = ""
    severe: list[int] = field(default_factory=list)   # those found in pass 1

    def good(self, n: int) -> list[int]:
        bad = set(self.outliers)
        return [i for i in range(n) if i not in bad]

    @property
    def minor(self) -> list[int]:
        return [i for i in self.outliers if i not in set(self.severe)]


def stack(curves: list[Curve]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(q, I[n_shots, n_q], σ[n_shots, n_q]) on the first curve's q (others
    interpolated, NaN outside their range)."""
    q = curves[0].q
    intensities, errors = [], []
    for curve in curves:
        if len(curve.q) == len(q) and np.allclose(curve.q, q, rtol=1e-6, atol=0):
            intensities.append(curve.intensity)
            errors.append(curve.error)
        else:
            order = np.argsort(curve.q)
            intensities.append(np.interp(q, curve.q[order], curve.intensity[order], left=np.nan, right=np.nan))
            errors.append(np.interp(q, curve.q[order], curve.error[order], left=np.nan, right=np.nan))
    return q, np.vstack(intensities), np.vstack(errors)


def _centre_spread(values: np.ndarray, reference: list[int], floor: float = 0.0) -> tuple[float, float]:
    """Median and robust sigma (1.4826 · MAD) of ``values`` over the reference shots."""
    v = values[reference]
    v = v[np.isfinite(v)]
    if not len(v):
        return np.nan, np.inf
    centre = float(np.median(v))
    sigma = 1.4826 * float(np.median(np.abs(v - centre)))
    return centre, max(sigma, floor, 1e-12)


def find_outliers(curves: list[Curve], params: OutlierParams | None = None) -> OutlierResult:
    params = params or OutlierParams()
    n = len(curves)
    if n < 3:
        return OutlierResult([], note="fewer than 3 shots: no outlier test")
    q, intensity, error = stack(curves)
    window = (q >= params.q1) & (q <= params.q2)
    if window.sum() < 5:
        return OutlierResult([], note=f"fewer than 5 points in q {params.q1:g}–{params.q2:g}: no outlier test")
    q, intensity, error = q[window], intensity[:, window], error[:, window]
    test = _biosaxs if params.method == "biosaxs" else _chi2
    everyone = list(range(n))
    severe, _scores = test(q, intensity, error, everyone, params.n_severe, params)
    remaining = [i for i in everyone if i not in set(severe)]
    if len(remaining) < 3:              # nothing left to judge the others by
        return OutlierResult(sorted(severe), _scores, severe=sorted(severe),
                             note="fewer than 3 shots after removing severe outliers")
    minor, scores = test(q, intensity, error, remaining, params.n_mad, params)
    return OutlierResult(sorted(set(severe) | set(minor)), scores, severe=sorted(severe))


def _chi2(q, intensity, error, reference_set: list[int], threshold: float,
          params: OutlierParams) -> tuple[list[int], dict]:
    n = intensity.shape[0]
    low = q < params.q_split
    scale = np.full(n, np.nan)
    chi2 = np.full(n, np.nan)
    chi2_low = np.full(n, np.nan)
    points = np.zeros(n)
    points_low = np.zeros(n)
    for k in range(n):
        # Leave-one-out: the shot's own noise is not in its reference (with an
        # even number of shots the plain median sits between the two middle
        # shots, which then look better than the rest).
        others = [i for i in reference_set if i != k]
        reference = np.nanmedian(intensity[others], axis=0)
        valid = (np.isfinite(intensity[k]) & np.isfinite(error[k]) & (error[k] > 0)
                 & np.isfinite(reference))
        if valid.sum() < 5:
            continue
        w = 1.0 / error[k, valid] ** 2
        ref, data = reference[valid], intensity[k, valid]
        scale[k] = np.sum(w * data * ref) / np.sum(w * ref * ref)       # weighted least squares
        residual = ((data - scale[k] * ref) / error[k, valid]) ** 2
        chi2[k], points[k] = residual.mean(), valid.sum()
        in_low = low[valid]
        if in_low.sum() >= 5:
            chi2_low[k], points_low[k] = residual[in_low].mean(), in_low.sum()

    centre, sigma = _centre_spread(scale, reference_set, params.min_scale_sigma)
    flagged = np.abs(scale - centre) > threshold * sigma
    for values, count in ((chi2, points), (chi2_low, points_low)):
        if np.all(np.isnan(values)):
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            logs = np.log(values)
        # Pure noise: log of a reduced chi2 over N points scatters by sqrt(2 / N)
        # -- the least spread to assume, however alike the shots happen to be.
        floor = np.sqrt(2.0 / max(float(np.nanmedian(count[reference_set])), 1.0))
        centre, sigma = _centre_spread(logs, reference_set, floor)
        flagged |= (logs > centre + threshold * sigma) & (logs >= centre + np.log(params.min_ratio))
    flagged &= np.isfinite(scale)
    return [int(i) for i in np.flatnonzero(flagged)], {"scale": scale, "chi2_shape": chi2, "chi2_shape_low": chi2_low}


def _log(values: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        result = np.log10(values)
    result[~np.isfinite(result)] = np.nan
    return result


def _biosaxs(q, intensity, error, reference_set: list[int], threshold: float,
             params: OutlierParams) -> tuple[list[int], dict]:
    n = intensity.shape[0]
    usable = np.all(np.isfinite(intensity), axis=0)
    linear = intensity[:, usable]
    logs = _log(intensity)
    log_usable = np.all(np.isfinite(logs), axis=0)
    if log_usable.sum() >= 5:
        log_data = logs[:, log_usable]
    else:                                   # non-positive values: linear, as MATLAB's isLog = 0
        log_data = linear
    y2 = np.sqrt(np.sum(linear ** 2, axis=1))
    norms = np.sqrt(np.sum(log_data ** 2, axis=1))
    cheby_med = np.full(n, np.nan)
    decorrelation = np.full(n, np.nan)
    for k in range(n):
        others = [m for m in reference_set if m != k]
        cheby_med[k] = np.median([np.max(np.abs(log_data[k] - log_data[m])) for m in others])
        decorrelation[k] = 1.0 - np.median([np.sum(log_data[k] * log_data[m]) / (norms[k] * norms[m])
                                            for m in others])
    centre, sigma = _centre_spread(y2, reference_set, 1e-3 * float(np.nanmedian(y2)))
    flagged = np.abs(y2 - centre) > threshold * sigma
    for values in (cheby_med, decorrelation):
        # These cluster tightly, so they must also be well above the median.
        centre, sigma = _centre_spread(values, reference_set, 1e-3 * abs(float(np.nanmedian(values))))
        flagged |= (values > centre + threshold * sigma) & (values >= params.min_ratio * centre)
    return [int(i) for i in np.flatnonzero(flagged)], {"y2": y2, "chebyshev": cheby_med, "1-correlation": decorrelation}


# -- radiation damage --------------------------------------------------------------


@dataclass
class DamageTrend:
    serial2: np.ndarray          # good shots
    level: np.ndarray            # their I(low q) / mean
    all_serial2: np.ndarray      # every shot, for the plot
    all_level: np.ndarray
    slope: float = 0.0           # per shot, relative
    slope_err: float = 0.0
    drift: float = 0.0           # fitted change first -> last good shot, relative
    n_sigma: float = 0.0
    verdict: str = "not tested"

    min_drift: float = MIN_DRIFT

    @property
    def severity(self) -> int:
        """0 none, 1 detectable, 2 significant, 3 severe."""
        if abs(self.drift) < self.min_drift:
            return 0
        return 0 if self.n_sigma < 2 else 1 if self.n_sigma < 3 else 2 if self.n_sigma < 5 else 3


def low_q_level(curves: list[Curve], q1: float, q_max: float = DAMAGE_Q_MAX) -> np.ndarray:
    """Mean intensity of each shot over q1 <= q <= q_max (at least 5 points)."""
    q, intensity, _error = stack(curves)
    window = (q >= q1) & (q <= q_max)
    if window.sum() < 5:
        start = int(np.searchsorted(q, q1))
        window = np.zeros(len(q), bool)
        window[start:start + 10] = True
    return np.nanmean(intensity[:, window], axis=1)


def damage_trend(curves: list[Curve], serial2: list[int], good: list[int], q1: float,
                 q_max: float = DAMAGE_Q_MAX) -> DamageTrend:
    levels = low_q_level(curves, q1, q_max)
    serial2 = np.asarray(serial2, float)
    reference = np.nanmean(levels[good]) if good else np.nanmean(levels)
    if not np.isfinite(reference) or reference == 0:
        reference = 1.0
    relative = levels / reference
    trend = DamageTrend(serial2[good], relative[good], serial2, relative)
    if len(good) < 4:
        trend.verdict = "not tested (fewer than 4 good shots)"
        return trend
    x, y = serial2[good], relative[good]
    design = np.vstack([x - x.mean(), np.ones_like(x)]).T
    coef, _res, _rank, _sv = np.linalg.lstsq(design, y, rcond=None)
    residual = y - design @ coef
    dof = len(x) - 2
    s2 = float(residual @ residual) / dof if dof > 0 else 0.0
    sxx = float(np.sum((x - x.mean()) ** 2))
    trend.slope = float(coef[0])
    trend.slope_err = float(np.sqrt(s2 / sxx)) if sxx > 0 else 0.0
    trend.drift = trend.slope * float(x.max() - x.min())
    trend.n_sigma = abs(trend.slope) / trend.slope_err if trend.slope_err > 0 else (
        0.0 if trend.slope == 0 else np.inf)
    if trend.severity == 0:
        trend.verdict = "no damage detected"
    else:
        kind = "aggregation" if trend.slope > 0 else "break-down"
        level = ("DETECTABLE (2–3σ)", "SIGNIFICANT (3–5σ)", "SEVERE (≥ 5σ)")[trend.severity - 1]
        trend.verdict = f"radiation-induced {kind}, {level}"
    trend.verdict += f"; I(low q) drift {100 * trend.drift:+.1f}% ({trend.n_sigma:.1f}σ)"
    return trend
