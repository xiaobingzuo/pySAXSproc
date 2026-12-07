"""The q array: where the 1-D profile's points sit.

Port of ``qCalibration.mlapp``'s ``updateQarray`` and its helpers
``updateComLinearQ`` / ``updateComLogLinearQ``, plus a ``3Log`` mode that
MATLAB did not have.  Modes, with MATLAB's ``qChoice`` numbers (they are
saved in setup files):

====================  =======  ================================================
mode                  qChoice  points
====================  =======  ================================================
``Pixel``             1        one bin per pixel of radius, ``linspace(0, qMax, N)``
``Linear``            2        ``linspace(qMin, qMax, N)``
``CombLinear``        3        ``qMin:dq1:q2``, then ``dq2`` to ``q3``, then ``dq3``
``Log``               4        ``logspace(log10 qMin, log10 qMax, N)``
``CombLogLinear``     5        ``logPts`` log-spaced to ``q2``, then linear
``3Log``              6        three log-spaced segments with their own counts
====================  =======  ================================================

``comb`` is the 5-element parameter array (MATLAB's ``combQs``).  Its meaning
depends on the mode:

* CombLinear: ``[dq1, q2, dq2, q3, dq3]`` -- a negative ``q2`` (or ``q3``)
  means "no further segment";
* CombLogLinear: ``[q2, logPts, dq2, q3, dq3]``;
* 3Log: ``[n1, q2, n2, q3, n3]`` -- ``n1`` points from q min to q2, ``n2``
  more up to q3, ``n3`` more up to q max, so there are exactly
  ``n1 + n2 + n3`` points.

**No q value appears twice.**  Each segment after the first starts one step
past the previous segment's end, and any point that still coincides with its
neighbour (rounding, a segment end landing on q max) is dropped.  A repeated
q would make two bins share a position and leave one of them empty.
"""

from __future__ import annotations

import numpy as np

# Defaults for the segmented modes live with the settings; re-exported here.
from ..model.settings import COMB_DEFAULTS  # noqa: F401

#: Mode name -> ``qChoice``.  1-5 are MATLAB's; 6 (3Log) is pySAXSproc's.
Q_CHOICE: dict[str, int] = {
    "Pixel": 1,
    "Linear": 2,
    "CombLinear": 3,
    "Log": 4,
    "CombLogLinear": 5,
    "3Log": 6,
}
Q_MODES: tuple[str, ...] = tuple(Q_CHOICE)

#: Spellings found in saved files.  qCalibration's ``updateQarray`` stores
#: ``'Log'`` but its own ``syncScatt`` only recognises ``'LogQ'``.
MODE_ALIASES: dict[str, str] = {"LogQ": "Log", "log": "Log", "linear": "Linear"}


class QArrayError(ValueError):
    """The q settings do not describe a usable array."""


def _colon(start: float, step: float, stop: float) -> np.ndarray:
    """MATLAB's ``start:step:stop`` (inclusive, tolerant of rounding)."""
    if step <= 0 or stop < start:
        return np.empty(0)
    count = int(np.floor((stop - start) / step + 1e-10)) + 1
    return start + step * np.arange(count)


def _log_after(start: float, stop: float, count: int) -> np.ndarray:
    """``count`` log-spaced points after ``start``, the last one at ``stop``."""
    return np.logspace(np.log10(start), np.log10(stop), count + 1)[1:]


def remove_duplicates(q: np.ndarray) -> np.ndarray:
    """Drop points equal (to rounding) to the one before; assumes ascending."""
    q = np.asarray(q, dtype=float)
    if len(q) < 2:
        return q
    tolerance = 1e-9 * np.maximum(np.abs(q[1:]), 1e-12)
    keep = np.concatenate([[True], np.diff(q) > tolerance])
    return q[keep]


def pixel_bin_count(beam_x: float, beam_y: float, rows: int, columns: int) -> int:
    """Number of one-pixel-wide radial bins from the beam to the furthest corner.

    MATLAB's ``pixelBaseQ`` is P-code and cannot be read; this is the
    natural reading of its name and of how its result is used.
    """
    corners = np.array([[1, 1], [columns, 1], [1, rows], [columns, rows]], dtype=float)
    distance = np.hypot(corners[:, 0] - beam_x, corners[:, 1] - beam_y)
    return int(np.ceil(distance.max())) + 1


def _count(value: float, name: str) -> int:
    count = int(round(value))
    if count < 1 or abs(value - count) > 1e-9:
        raise QArrayError(f"{name} must be a whole number of at least 1.")
    return count


def make_q_array(
    mode: str,
    q_min: float,
    q_max: float,
    q_num: int,
    comb: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0),
    pixel_bins: int | None = None,
) -> np.ndarray:
    """Build the q array.  Raises :class:`QArrayError` with a readable reason.

    ``pixel_bins`` is required for ``Pixel`` mode (see :func:`pixel_bin_count`).
    """
    q = _make(MODE_ALIASES.get(mode, mode), q_min, q_max, q_num, comb, pixel_bins)
    return remove_duplicates(q)


def _make(mode, q_min, q_max, q_num, comb, pixel_bins) -> np.ndarray:
    if q_max <= q_min and mode != "Pixel":
        raise QArrayError("q max must be larger than q min.")

    if mode == "Pixel":
        if not pixel_bins or pixel_bins < 2:
            raise QArrayError("Pixel mode needs the beam centre and detector size.")
        if q_max <= 0:
            raise QArrayError("q max must be positive.")
        return np.linspace(0.0, q_max, int(pixel_bins))

    if mode == "Linear":
        if q_num < 2:
            raise QArrayError("Need at least 2 points.")
        return np.linspace(q_min, q_max, int(q_num))

    if mode == "Log":
        if q_min <= 0:
            raise QArrayError("q min must be positive for log spacing.")
        if q_num < 2:
            raise QArrayError("Need at least 2 points.")
        return np.logspace(np.log10(q_min), np.log10(q_max), int(q_num))

    a, b, c, d, e = (float(v) for v in (list(comb) + [0.0] * 5)[:5])

    if mode == "CombLinear":
        dq1, q2, dq2, q3, dq3 = a, b, c, d, e
        if dq1 <= 0:
            raise QArrayError("dq1 must be positive.")
        # A segment boundary at or past q max just ends the array there
        # (MATLAB refused "q3 >= q max"; with fixed defaults that would make
        # every detector with a smaller q range an error).
        if q2 < 0 or q2 >= q_max:
            return _colon(q_min, dq1, q_max)
        if q2 <= q_min:
            raise QArrayError("q2 must be larger than q min (or negative for one segment).")
        first = _colon(q_min, dq1, q2)
        if dq2 <= 0:
            raise QArrayError("dq2 must be positive.")
        if q3 < 0 or q3 >= q_max:
            return np.concatenate([first, _colon(q2 + dq2, dq2, q_max)])
        if q3 <= q2:
            raise QArrayError("q3 must be larger than q2 (or negative for two segments).")
        if dq3 <= 0:
            raise QArrayError("dq3 must be positive.")
        return np.concatenate(
            [first, _colon(q2 + dq2, dq2, q3), _colon(q3 + dq3, dq3, q_max)]
        )

    if mode == "CombLogLinear":
        q2, log_points, dq2, q3, dq3 = a, b, c, d, e
        if q_min <= 0:
            raise QArrayError("q min must be positive for log spacing.")
        if not (q_min < q2 < q_max):
            raise QArrayError("q2 must lie between q min and q max.")
        first = np.logspace(np.log10(q_min), np.log10(q2), _count(log_points, "log points"))
        if dq2 <= 0:
            raise QArrayError("dq2 must be positive.")
        if q3 <= q2:
            raise QArrayError("q3 must be larger than q2.")
        if q3 >= q_max:
            return np.concatenate([first, _colon(q2 + dq2, dq2, q_max)])
        if dq3 <= 0:
            raise QArrayError("dq3 must be positive.")
        return np.concatenate(
            [first, _colon(q2 + dq2, dq2, q3), _colon(q3 + dq3, dq3, q_max)]
        )

    if mode == "3Log":
        n1, q2, n2, q3, n3 = a, b, c, d, e
        if q_min <= 0:
            raise QArrayError("q min must be positive for log spacing.")
        if not (q_min < q2 < q3 < q_max):
            raise QArrayError("Need q min < q2 < q3 < q max.")
        return np.concatenate([
            np.logspace(np.log10(q_min), np.log10(q2), _count(n1, "log points 1")),
            _log_after(q2, q3, _count(n2, "log points 2")),
            _log_after(q3, q_max, _count(n3, "log points 3")),
        ])

    raise QArrayError(f"Unknown q mode {mode!r}.")
