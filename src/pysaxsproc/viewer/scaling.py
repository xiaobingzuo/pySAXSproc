"""Intensity scaling and colour-limit maths for the image canvas.

Pure numpy, no Qt and no matplotlib, so the display logic that is easy to get
subtly wrong (log of non-positive counts, percentile limits on a mostly-empty
detector) can be unit-tested headlessly.
"""

from __future__ import annotations

import numpy as np

#: Intensity scalings offered in the viewer, matching SAXSimageviewer's
#: lin/log toggle plus a square-root option that is often kinder on SAXS data.
SCALINGS = ("linear", "log", "sqrt")

#: Colormaps offered in the UI.  'jet' is first because that is what the
#: MATLAB viewer defaults to and users compare screenshots against it.
COLORMAPS = ("jet", "viridis", "gray", "inferno", "turbo", "hot", "cividis")

#: Scaling the viewer starts in.  SAXS patterns span several decades, so a
#: linear start shows a bright beamstop surrounded by black.
DEFAULT_SCALING = "log"

#: Colour limits the viewer starts in, **in the units of the scaled image** --
#: so with DEFAULT_SCALING these are log10(counts), i.e. 1 to 100 000 counts.
#: Fixed limits rather than per-image autoscaling are the default on purpose:
#: stepping through a scan series is a comparison, and limits that move with
#: each file make two frames impossible to compare by eye.  The "Auto" box in
#: the Display group opts into per-image limits.
DEFAULT_LIMITS = (0.0, 5.0)

#: Value substituted for non-positive pixels before taking a log.  Detector
#: images legitimately contain zeros (unexposed) and negatives (after offset
#: subtraction or on masked pixels); both must not become NaN/-inf.
LOG_FLOOR = 1e-3


def apply_scaling(image: np.ndarray, scaling: str) -> np.ndarray:
    """Transform intensities for display.

    Non-positive pixels are clipped to :data:`LOG_FLOOR` (log) or 0 (sqrt)
    rather than producing NaNs, which would punch holes in the colormap and
    make masked regions indistinguishable from detector gaps.
    """
    if scaling == "linear":
        return image
    if scaling == "log":
        return np.log10(np.maximum(image, LOG_FLOOR))
    if scaling == "sqrt":
        return np.sqrt(np.maximum(image, 0.0))
    raise ValueError(f"Unknown scaling {scaling!r}; expected one of {SCALINGS}.")


def auto_limits(
    image: np.ndarray,
    scaling: str = "linear",
    *,
    low_percentile: float = 1.0,
    high_percentile: float = 99.5,
) -> tuple[float, float]:
    """Pick colour limits from percentiles of the *scaled* image.

    Percentiles rather than min/max because a handful of hot pixels or the
    direct-beam spot would otherwise compress the whole pattern into the
    bottom of the colour range -- the single most common complaint about
    naive SAXS viewers.

    Pixels that are exactly zero are excluded: masked-out regions and
    inter-module gaps are usually a large fraction of the detector and would
    drag the low limit down to zero on every image.
    """
    finite = image[np.isfinite(image)]
    if finite.size == 0:
        return (0.0, 1.0)

    non_zero = finite[finite != 0.0]
    sample = non_zero if non_zero.size else finite

    scaled = apply_scaling(sample, scaling)
    low = float(np.percentile(scaled, low_percentile))
    high = float(np.percentile(scaled, high_percentile))

    if not np.isfinite(low):
        low = 0.0
    if not np.isfinite(high) or high <= low:
        # The percentiles coincide: either a flat image, or one where almost
        # every pixel holds the same value and the range lives in a few
        # outliers.  Widen by a small relative amount rather than falling back
        # to min/max, which would hand the colour range straight to the
        # outliers this function exists to suppress.
        high = low + max(abs(low) * 0.1, 1.0)
    return (low, high)


def format_pixel_readout(
    column: float, row: float, value: float | None, *, q: float | None = None
) -> str:
    """Status-bar text for the pixel under the cursor.

    Coordinates are reported 1-based to match MATLAB and the beam-centre
    values stored in existing ``.mat`` calibration files, so a user can read a
    centre off the screen and type it straight into the calibration panel.
    """
    text = f"x = {int(column) + 1}, y = {int(row) + 1}"
    if value is None:
        return text + ", I = -"
    text += f", I = {value:.4g}"
    if q is not None:
        text += f", q = {q:.5f} Å⁻¹"
    return text
