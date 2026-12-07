"""Refining beam centre, distance and yaw against found ring peaks.

Replaces detQCalib's::

    [xval, fval] = fminsearchcon(@(x) tiltcircle2(x, calibrant), x0, lb, ub)

with ``x = [beamX beamY SDD/pixelSize yaw]`` and ``lb``/``ub`` = ``x0 ∓ delta``.

``tiltcircle2`` exists only as an obfuscated ``.p`` file, so its cost function
cannot be read.  The cost here is the plain one the model suggests: the sum
over all peaks of ``(q_model(x, y) − q_ring)²``.  It was validated on the one
real dataset available -- the ring points saved in
``CMS_SAXS/qCalDataExample.mat`` -- where fitting from two different starts
lands within 0.1 px (x), 0.7 px (y) and 0.1 % (SDD) of the geometry MATLAB
stored alongside them.  Because the cost differs, the *penalty value* is not
comparable with the "Fitting penalty" MATLAB printed; the geometry is.

``fminsearchcon`` is bounded Nelder-Mead, and so is this (scipy's
``method="Nelder-Mead"`` with ``bounds``).  Two improvements over a direct
transliteration:

* Parameters are optimised in units of their allowed range, so a 50 px beam
  window and a 2° yaw window get comparable initial simplex steps.  Without
  this the simplex starts 5 % of each value wide -- 0.75° of yaw but only a
  fraction of a pixel for a beam centre near 0, and nothing at all for a
  parameter that starts at exactly 0.
* A parameter with a zero range is *fixed* -- dropped from the optimisation --
  rather than handed to the optimiser with ``lb == ub``.  The detector
  presets use ``dYaw = 0`` this way for the SAXS detectors.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize

from .peaks import RingPeaks
from .tilt import TiltGeometry, q_at

#: Fitted parameters, in MATLAB's ``x`` order.
PARAMETERS: tuple[str, ...] = ("beam_x", "beam_y", "sdd_px", "yaw_deg")


@dataclass(frozen=True)
class RingResidual:
    """Per-ring summary: how far the fitted model puts its peaks from ``q``."""

    q: float
    count: int
    mean: float   # mean of q_model - q, 1/Å
    rms: float


@dataclass
class FitResult:
    initial: TiltGeometry
    geometry: TiltGeometry
    cost: float
    initial_cost: float
    n_points: int
    rms_q: float
    rings: list[RingResidual] = field(default_factory=list)
    free: tuple[str, ...] = ()
    at_bound: tuple[str, ...] = ()
    success: bool = True
    message: str = ""


def _stack(rings: list[RingPeaks]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    xs = np.concatenate([ring.points[:, 0] for ring in rings])
    ys = np.concatenate([ring.points[:, 1] for ring in rings])
    qs = np.concatenate([np.full(ring.count, ring.q) for ring in rings])
    return xs, ys, qs


def cost(geometry: TiltGeometry, rings: list[RingPeaks]) -> float:
    """Sum of squared q residuals over every peak."""
    if not rings:
        return 0.0
    xs, ys, qs = _stack(rings)
    return float(np.sum((q_at(xs, ys, geometry) - qs) ** 2))


def ring_residuals(geometry: TiltGeometry, rings: list[RingPeaks]) -> list[RingResidual]:
    summary = []
    for ring in rings:
        delta = q_at(ring.points[:, 0], ring.points[:, 1], geometry) - ring.q
        summary.append(
            RingResidual(
                q=ring.q,
                count=ring.count,
                mean=float(delta.mean()),
                rms=float(np.sqrt(np.mean(delta ** 2))),
            )
        )
    return summary


def fit_geometry(
    rings: list[RingPeaks],
    initial: TiltGeometry,
    half_widths: dict[str, float],
) -> FitResult:
    """Fit beam centre, SDD (pixel units) and yaw to the peaks in ``rings``.

    ``half_widths`` maps each name in :data:`PARAMETERS` to the allowed
    deviation from ``initial`` -- detQCalib's ``dBeamX``, ``dBeamY``,
    ``dSDD / pixelSize`` and ``dYaw``.  Zero or missing means "hold fixed".
    """
    start = np.array([getattr(initial, name) for name in PARAMETERS], dtype=float)
    scale = np.array([abs(float(half_widths.get(name, 0.0))) for name in PARAMETERS])
    free = scale > 0
    free_names = tuple(name for name, on in zip(PARAMETERS, free) if on)

    initial_cost = cost(initial, rings)
    n_points = sum(ring.count for ring in rings)

    def geometry_for(unit: np.ndarray) -> TiltGeometry:
        values = start.copy()
        values[free] = start[free] + unit * scale[free]
        return initial.replace(**dict(zip(PARAMETERS, values)))

    if n_points == 0 or not free.any():
        message = "no peaks to fit" if n_points == 0 else "all parameters fixed"
        return FitResult(
            initial=initial,
            geometry=initial,
            cost=initial_cost,
            initial_cost=initial_cost,
            n_points=n_points,
            rms_q=float(np.sqrt(initial_cost / n_points)) if n_points else 0.0,
            rings=ring_residuals(initial, rings),
            free=free_names,
            success=False,
            message=message,
        )

    xs, ys, qs = _stack(rings)

    def objective(unit: np.ndarray) -> float:
        return float(np.sum((q_at(xs, ys, geometry_for(unit)) - qs) ** 2))

    dimensions = int(free.sum())
    simplex = np.vstack([np.zeros(dimensions), 0.25 * np.eye(dimensions)])
    result = minimize(
        objective,
        np.zeros(dimensions),
        method="Nelder-Mead",
        bounds=[(-1.0, 1.0)] * dimensions,
        options={
            "initial_simplex": simplex,
            "xatol": 1e-7,
            "fatol": 1e-16,
            "maxiter": 400 * dimensions,
            "maxfev": 800 * dimensions,
        },
    )
    fitted = geometry_for(result.x)
    final_cost = float(result.fun)
    at_bound = tuple(
        name for name, value in zip(free_names, result.x) if abs(value) > 0.999
    )
    return FitResult(
        initial=initial,
        geometry=fitted,
        cost=final_cost,
        initial_cost=initial_cost,
        n_points=n_points,
        rms_q=float(np.sqrt(final_cost / n_points)),
        rings=ring_residuals(fitted, rings),
        free=free_names,
        at_bound=at_bound,
        success=bool(result.success),
        message=str(result.message),
    )
