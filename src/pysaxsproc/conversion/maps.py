"""Per-pixel maps for 2-D -> 1-D conversion.

* :func:`q_map` -- q at every pixel.  Replaces the q half of
  ``calQCorrMaps.c``; uses the Phase 2 tilt model, which reproduces MATLAB's
  stored ``qMap`` to 6e-7 1/Å (``TestAgainstMatlab``).
* :func:`correction_map` -- MATLAB's ``qCMap``, the solid-angle-type
  correction.  Reproduces the stored map to 5e-8 relative.
* :func:`q_index_map` -- which q bin each pixel belongs to.  Replaces
  ``calQRMap.c``.

All maps are in display orientation with 1-based pixel coordinates folded in,
so ``map[r, c]`` belongs to the pixel MATLAB calls ``(x=c+1, y=r+1)``.
"""

from __future__ import annotations

import numpy as np

from ..calibration.tilt import TiltGeometry, q_at


def pixel_grid(shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """1-based ``(x, y)`` coordinate arrays for an image of ``shape``."""
    rows, columns = shape
    y, x = np.mgrid[1 : rows + 1, 1 : columns + 1]
    return x.astype(float), y.astype(float)


def q_map(geometry: TiltGeometry, shape: tuple[int, int]) -> np.ndarray:
    x, y = pixel_grid(shape)
    return q_at(x, y, geometry)


def correction_map(geometry: TiltGeometry, shape: tuple[int, int]) -> np.ndarray:
    """MATLAB ``qCMap``: ``|r|² / cos α`` per pixel, in pixel units.

    ``r`` is the sample-to-pixel vector and ``α`` its angle to the reference
    vector ``(0, −SDDrel·sin yaw, SDDrel·cos² yaw)`` used by
    ``calQCorrMaps.c``.  Note the **cos²**: the true detector normal is
    ``(0, −sin yaw, cos yaw)``, and using it changes the map by up to 0.12 %
    on the MATLAB example (15° yaw).  The MATLAB form is kept on purpose --
    the map only scales each bin, and absolute-intensity coefficients in
    existing setup files were calibrated against it.  At yaw = 0 the two
    agree exactly.
    """
    x, y = pixel_grid(shape)
    yaw = np.deg2rad(geometry.yaw_deg)
    sdd = geometry.sdd_px
    px = x - geometry.beam_x
    py = (y - geometry.beam_y) * np.cos(yaw)
    pz = sdd + (y - geometry.beam_y) * np.sin(yaw)
    norm_r = np.sqrt(px ** 2 + py ** 2 + pz ** 2)
    ref = np.array([0.0, -sdd * np.sin(yaw), sdd * np.cos(yaw) ** 2])
    cos_alpha = (py * ref[1] + pz * ref[2]) / (np.linalg.norm(ref) * norm_r)
    return norm_r ** 2 / cos_alpha


def q_index_map(q: np.ndarray, q_array: np.ndarray) -> np.ndarray:
    """Nearest q bin for every pixel; ``-1`` outside ``[q_array[0], q_array[-1]]``.

    Matches ``calQRMap.c`` inside the range: a pixel between ``q[k]`` and
    ``q[k+1]`` goes to ``k`` if it is below the midpoint, else ``k+1`` (ties
    go up).  Outside the range MATLAB left the index at 0, silently adding
    every out-of-range pixel to the *first* bin -- harmless when the q range
    covers the detector (as it does by default), wrong as soon as someone
    narrows it.  Here they are excluded instead.
    """
    q_array = np.asarray(q_array, dtype=float)
    flat = np.asarray(q, dtype=float).ravel()
    upper = np.searchsorted(q_array, flat, side="left")
    upper = np.clip(upper, 1, len(q_array) - 1)
    lower = upper - 1
    below_midpoint = (flat - q_array[lower]) < 0.5 * (q_array[upper] - q_array[lower])
    index = np.where(below_midpoint, lower, upper)
    outside = (flat < q_array[0]) | (flat > q_array[-1]) | ~np.isfinite(flat)
    index[outside] = -1
    return index.reshape(np.shape(q))


def sector_mask(
    shape: tuple[int, int],
    beam_x: float,
    beam_y: float,
    start_deg: float,
    end_deg: float,
) -> np.ndarray:
    """Pixels whose azimuth lies anticlockwise from ``start_deg`` to ``end_deg``.

    Azimuth is measured in the displayed image, anticlockwise from +x, so
    90° points up the screen.  ``(350, 10)`` is the 20° wedge through 0°.

    Not a transliteration: qCalibration's ``genSectorMask`` builds a polygon
    from the two sector lines and the detector corners, and that polygon is
    wrong whenever the two lines meet different detector edges.  Simulated
    for a centred beam, 80–100° gives the expected 20° wedge but 30–60° and
    200–340° give the *complement* (see PROGRESS.md).
    """
    x, y = pixel_grid(shape)
    azimuth = np.degrees(np.arctan2(y - beam_y, x - beam_x)) % 360.0
    start = start_deg % 360.0
    span = (end_deg - start_deg) % 360.0
    if span == 0 and end_deg != start_deg:
        span = 360.0
    return ((azimuth - start) % 360.0) <= span
