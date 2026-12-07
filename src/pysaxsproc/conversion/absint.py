"""Absolute-intensity calibration: the coefficient that turns I(q) into cm⁻¹.

Port of qCalibration's ``absIntSelectData_Callback``.  Two standards:

* **Water** -- fit a cubic polynomial to the measured water curve over
  ``q_min..q_max`` (default 0.01–0.8 Å⁻¹) and compare its q → 0 value with
  water's known cross-section::

      coefficient = 0.01632 cm⁻¹ / p(0)

* **Glassy carbon** -- interpolate the measured curve onto the q points of a
  reference glassy-carbon curve over ``q_min..q_max`` (default 0.02–0.25 Å⁻¹)
  and average the ratio::

      coefficient = mean(I_reference / I_measured)

  The reference is ``data/GlassyCarbon_Laverage.dat`` (APS USAXS, Nov 2009),
  the same file qCalibration read from its ``GlassyCarbon`` folder.

The measured curve must come from the *same* pipeline the coefficient will be
applied in (same normalisation by It).  Differences from MATLAB:

* If the measured ``.dat`` was itself written with a coefficient (its header
  says "Scaled by Absolute Intensity Coefficient: c"), the result is
  multiplied by ``c`` so it is the total coefficient to enter -- MATLAB
  silently returned a *relative* factor in that case.
* Exact-zero points (empty q bins in MATLAB-written files) are ignored.
* Glassy carbon: reference points where the measured curve is undefined
  (outside its q range) or non-positive are skipped.  MATLAB's ``interp1``
  gave NaN there, which turned the whole mean into NaN.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import numpy as np

#: Water's differential scattering cross-section at q → 0, cm⁻¹ (qCalibration's
#: ``Io_water``; ~20 °C).
IO_WATER = 0.01632

#: Default q windows per standard, from qCalibration's ``AbsIntlistbox_Callback``.
DEFAULT_Q_RANGES: dict[str, tuple[float, float]] = {
    "Water": (0.01, 0.8),
    "Glassy Carbon": (0.02, 0.25),
}

REFERENCE_GLASSY_CARBON = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "GlassyCarbon_Laverage.dat",
)

_COEFF_RE = re.compile(r"Scaled by Absolute Intensity Coefficient:\s*([-+0-9.eE]+)")


@dataclass
class Curve:
    q: np.ndarray
    intensity: np.ndarray
    #: The coefficient this curve was already scaled by (from a .dat header).
    applied_coefficient: float = 1.0
    name: str = ""


def read_curve(path: str) -> Curve:
    """Read a 1-D profile: port of MATLAB ``readData``.

    Any line that parses as a row of numbers is data; everything else
    (``#`` headers, column-name lines) is skipped.  Rows with a different
    number of columns from the first data row are skipped too.
    """
    rows: list[list[float]] = []
    applied = 1.0
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            match = _COEFF_RE.search(line)
            if match:
                try:
                    applied = float(match.group(1))
                except ValueError:
                    pass
            parts = line.replace(",", " ").split()
            if not parts:
                continue
            try:
                values = [float(p) for p in parts]
            except ValueError:
                continue
            if rows and len(values) != len(rows[0]):
                continue
            rows.append(values)
    if not rows or len(rows[0]) < 2:
        raise ValueError(f"{os.path.basename(path)}: no two-column numeric data found")
    data = np.array(rows)
    return Curve(q=data[:, 0], intensity=data[:, 1], applied_coefficient=applied,
                 name=os.path.basename(path))


def _window(q: np.ndarray, q_min: float, q_max: float) -> np.ndarray:
    return (q >= q_min) & (q <= q_max) & np.isfinite(q)


def _measured(curve: Curve) -> np.ndarray:
    """Points that carry data.  Exact zeros are empty q bins: MATLAB's .dat
    files write a zero row for every bin with no pixels (beamstop, gaps), and
    fitting those as measurements would drag the result down."""
    return np.isfinite(curve.intensity) & (curve.intensity != 0)


@dataclass
class Calibration:
    standard: str
    coefficient: float      # the total coefficient to enter
    relative: float         # what this measurement alone gives
    q_min: float
    q_max: float
    points: int
    #: For plotting: q values and the model/reference the measurement was
    #: matched to (the cubic fit for water, the reference for glassy carbon).
    model_q: np.ndarray
    model_intensity: np.ndarray
    #: Relative scatter of the per-point ratios (glassy carbon), or the fit's
    #: rms residual relative to p(0) (water).  A large value means a bad match.
    spread: float
    detail: str = ""


def water_coefficient(curve: Curve, q_min: float = 0.01, q_max: float = 0.8,
                      io_water: float = IO_WATER) -> Calibration:
    window = _window(curve.q, q_min, q_max) & _measured(curve)
    if window.sum() < 4:
        raise ValueError(f"only {int(window.sum())} points between q = {q_min} and "
                         f"{q_max}; a cubic fit needs at least 4")
    q, intensity = curve.q[window], curve.intensity[window]
    poly = np.polyfit(q, intensity, 3)
    at_zero = poly[-1]
    if at_zero <= 0:
        raise ValueError(f"the cubic fit extrapolates to I(0) = {at_zero:.3g}, not positive")
    relative = io_water / at_zero
    fit = np.polyval(poly, q)
    return Calibration(
        standard="Water", coefficient=relative * curve.applied_coefficient,
        relative=relative, q_min=q_min, q_max=q_max, points=int(window.sum()),
        model_q=q, model_intensity=fit,
        spread=float(np.sqrt(np.mean((intensity - fit) ** 2)) / at_zero),
        detail=f"cubic fit I(0) = {at_zero:.5g}",
    )


def glassy_carbon_coefficient(curve: Curve, reference: Curve | None = None,
                              q_min: float = 0.02, q_max: float = 0.25) -> Calibration:
    reference = reference or read_curve(REFERENCE_GLASSY_CARBON)
    window = _window(reference.q, q_min, q_max)
    keep = _measured(curve)
    order = np.argsort(curve.q[keep])
    measured_q, measured_i = curve.q[keep][order], curve.intensity[keep][order]
    if len(measured_q) < 2:
        raise ValueError("the measured curve has fewer than 2 usable points")
    ref_q, ref_i = reference.q[window], reference.intensity[window]
    inside = (ref_q >= measured_q[0]) & (ref_q <= measured_q[-1])
    interpolated = np.full(ref_q.shape, np.nan)
    interpolated[inside] = np.interp(ref_q[inside], measured_q, measured_i)
    usable = inside & (interpolated > 0) & np.isfinite(ref_i)
    if usable.sum() < 2:
        raise ValueError(f"the measurement does not overlap the reference between "
                         f"q = {q_min} and {q_max}")
    ratios = ref_i[usable] / interpolated[usable]
    relative = float(np.mean(ratios))
    return Calibration(
        standard="Glassy Carbon", coefficient=relative * curve.applied_coefficient,
        relative=relative, q_min=q_min, q_max=q_max, points=int(usable.sum()),
        model_q=ref_q[usable], model_intensity=ref_i[usable],
        spread=float(np.std(ratios) / relative),
        detail=f"{int(usable.sum())} reference points; ratio scatter "
               f"{100 * np.std(ratios) / relative:.1f} %",
    )


def calibrate(standard: str, curve: Curve, q_min: float, q_max: float) -> Calibration:
    if standard == "Water":
        return water_coefficient(curve, q_min, q_max)
    if standard == "Glassy Carbon":
        return glassy_carbon_coefficient(curve, q_min=q_min, q_max=q_max)
    raise ValueError(f"no calibration for standard {standard!r}")
