"""Detector geometry calibration (Phase 2, replaces ``detQCalib.mlapp``).

Everything importable from here is Qt-free.  The GUI lives in
:mod:`pysaxsproc.calibration.panel` and is imported only by the app.
"""

from .fit import PARAMETERS, FitResult, RingResidual, cost, fit_geometry
from .peaks import (
    DEFAULT_MIN_R,
    DEFAULT_SEARCH_POINTS,
    RingPeaks,
    find_ring_peaks,
    fit_slice,
)
from .tilt import (
    RingTrace,
    TiltGeometry,
    q_at,
    q_to_two_theta,
    ring_radius,
    ring_trace,
    two_theta_at,
)

__all__ = [
    "DEFAULT_MIN_R",
    "DEFAULT_SEARCH_POINTS",
    "PARAMETERS",
    "FitResult",
    "RingPeaks",
    "RingResidual",
    "RingTrace",
    "TiltGeometry",
    "cost",
    "find_ring_peaks",
    "fit_geometry",
    "fit_slice",
    "q_at",
    "q_to_two_theta",
    "ring_radius",
    "ring_trace",
    "two_theta_at",
]
