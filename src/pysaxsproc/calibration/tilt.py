"""The tilted-detector scattering model shared by calibration and conversion.

Geometry
--------
The detector is rotated by ``yaw`` about its horizontal (x) axis through the
beam centre.  A pixel at ``(dx, dy) = (x - beam_x, y - beam_y)`` therefore sits
at lab position::

    (dx,  dy * cos(yaw),  SDDrel + dy * sin(yaw))

with the sample at the origin and the direct beam along +z, all in pixel
units (``SDDrel = SDD / pixel_size``).  The scattering angle follows from
``tan(2θ) = |(x, y)| / z``.

This is the convention of ``calQCorrMaps.c`` and ``calculateQringsYaw.m``,
and it was checked against MATLAB's own output rather than taken on trust:

* ``qMap`` stored in ``CMS_SAXS/qCalDataExample.mat`` (computed by the C MEX
  file) is reproduced to 6e-7 1/Å by :func:`q_at` evaluated at **1-based**
  pixel coordinates -- so beam centres, ring points and the q-map all live in
  MATLAB's 1-based frame, and code here must too.
* The refined ring points in that same file have a q scatter of ~0.0008 1/Å
  under this model, and ~0.004 with the sign of the ``sin(yaw)`` term flipped.

Coordinates are MATLAB's: 1-based, ``x`` = column, ``y`` = row of the
*flipped* image the viewer displays (see :mod:`pysaxsproc.io.loader`).  The
only place 1 is subtracted is when indexing a numpy array.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from ..model.constants import energy_to_wavelength


@dataclass(frozen=True)
class TiltGeometry:
    """The four fitted parameters plus the (fixed) wavelength.

    ``sdd_px`` is MATLAB's ``SDDrel``: the sample-detector distance divided by
    the pixel size.  Fitting in pixel units, as detQCalib does, means the
    pixel size never enters the model -- it is only needed to report mm.
    """

    beam_x: float
    beam_y: float
    sdd_px: float
    yaw_deg: float
    wavelength_a: float

    @classmethod
    def from_values(
        cls,
        beam_x: float,
        beam_y: float,
        sdd_mm: float,
        yaw_deg: float,
        energy_kev: float,
        pixel_size_mm: float,
    ) -> "TiltGeometry":
        return cls(
            beam_x=float(beam_x),
            beam_y=float(beam_y),
            sdd_px=float(sdd_mm) / float(pixel_size_mm),
            yaw_deg=float(yaw_deg),
            wavelength_a=energy_to_wavelength(float(energy_kev)),
        )

    @classmethod
    def from_scattering(cls, geometry) -> "TiltGeometry":
        """Build from a :class:`~pysaxsproc.model.geometry.ScatteringGeometry`."""
        return cls.from_values(
            geometry.beam_x,
            geometry.beam_y,
            geometry.sdd_mm,
            geometry.yaw_deg,
            geometry.energy_kev,
            geometry.pixel_size_mm,
        )

    def replace(self, **changes) -> "TiltGeometry":
        return replace(self, **changes)


def q_to_two_theta(q, wavelength_a: float):
    """Scattering angle 2θ (radians) for momentum transfer ``q`` (1/Å).

    Port of MATLAB ``q2rad2``.  Returns NaN where ``q`` exceeds ``4π/λ``
    (no such reflection at this energy) instead of MATLAB's complex number.
    """
    with np.errstate(invalid="ignore"):
        return 2.0 * np.arcsin(np.asarray(q, dtype=float) * wavelength_a / (4.0 * np.pi))


def two_theta_at(x, y, geometry: TiltGeometry):
    """2θ (radians) at 1-based pixel coordinates ``(x, y)``."""
    yaw = np.deg2rad(geometry.yaw_deg)
    dx = np.asarray(x, dtype=float) - geometry.beam_x
    dy = np.asarray(y, dtype=float) - geometry.beam_y
    lateral = np.hypot(dx, dy * np.cos(yaw))
    depth = geometry.sdd_px + dy * np.sin(yaw)
    # arctan2 rather than arctan(lateral / depth): it stays correct past 90°
    # and at the beam centre itself, where both are zero.
    return np.arctan2(lateral, depth)


def q_at(x, y, geometry: TiltGeometry):
    """Momentum transfer q (1/Å) at 1-based pixel coordinates ``(x, y)``."""
    return 4.0 * np.pi / geometry.wavelength_a * np.sin(0.5 * two_theta_at(x, y, geometry))


def ring_radius(phi, two_theta: float, geometry: TiltGeometry):
    """Distance in pixels from the beam centre to the 2θ ring along azimuth ``phi``.

    ``phi`` is measured in the detector plane, anticlockwise from +x.  Solving
    ``tan(2θ) = r·√m / (SDDrel + r·k)`` with ``m = cos²φ + cos²(yaw)·sin²φ``
    and ``k = sin(yaw)·sinφ`` for ``r`` gives the closed form::

        r = t·SDDrel / (√m − t·k),     t = tan(2θ)

    The denominator is positive exactly when the ray hits the detector in
    front of the sample; elsewhere (the open side of a hyperbolic ring at
    large tilt) there is no intersection and NaN is returned.
    """
    phi = np.asarray(phi, dtype=float)
    if not (0.0 < two_theta < np.pi / 2):
        return np.full(phi.shape, np.nan)
    yaw = np.deg2rad(geometry.yaw_deg)
    t = np.tan(two_theta)
    root_m = np.sqrt(np.cos(phi) ** 2 + (np.cos(yaw) * np.sin(phi)) ** 2)
    denominator = root_m - t * np.sin(yaw) * np.sin(phi)
    with np.errstate(divide="ignore", invalid="ignore"):
        radius = t * geometry.sdd_px / denominator
    return np.where(denominator > 1e-12, radius, np.nan)


def q_lookup_for(geometry):
    """``lookup(column, row) -> q`` for 0-based array indices, or None.

    For the cursor readout.  Returns None while the geometry cannot give a
    meaningful q -- no beam centre yet, or a non-positive distance, energy or
    pixel size -- so the status bar shows nothing rather than nonsense.
    """
    if not (geometry.beam_x and geometry.beam_y):
        return None
    if min(geometry.sdd_mm, geometry.energy_kev, geometry.pixel_size_mm) <= 0:
        return None
    tilt = TiltGeometry.from_scattering(geometry)
    return lambda column, row: float(q_at(column + 1, row + 1, tilt))


@dataclass(frozen=True)
class RingTrace:
    """Points along one calibrant ring and its search band.

    Each array is ``(n, 2)`` of 1-based ``(x, y)``.  Azimuths where the ring
    does not exist are NaN, which matplotlib draws as a gap -- so a ring
    that runs off a tilted detector shows as an arc, not a wrong closed loop.
    ``inner[i]`` and ``outer[i]`` are the two ends of the radial slice that
    the peak search fits across at azimuth ``i``.
    """

    q: float
    centre: np.ndarray
    inner: np.ndarray
    outer: np.ndarray


def ring_trace(
    q: float,
    geometry: TiltGeometry,
    n_points: int = 360,
    band_width: float = 0.0,
) -> RingTrace:
    """Predict where ring ``q`` falls on the detector.

    Replaces MATLAB's ``calculateQrings`` (circle) and ``calculateQringsYaw``
    (tilted).  Two deliberate differences:

    * One routine for all yaws.  detQCalib switched to the plain circle for
      ``yaw <= 5°`` and so drew rings that disagreed with the fit it was about
      to run, which *does* use yaw.  At yaw = 0 this reduces to the circle.
    * The ring is sampled uniformly in azimuth.  ``calculateQringsYaw`` steps
      along x and solves for y, which leaves gaps wherever the ring runs
      near-vertical and samples the sides of a ring sparsely.  MATLAB also
      rounded the circle radius to whole pixels; this does not.

    The band ends sit ``band_width / 2`` pixels inside and outside the ring
    along the radial direction from the beam centre, as in MATLAB.
    """
    phi = np.linspace(0.0, 2.0 * np.pi, int(n_points), endpoint=False)
    radius = ring_radius(phi, float(q_to_two_theta(q, geometry.wavelength_a)), geometry)
    unit = np.column_stack((np.cos(phi), np.sin(phi)))
    origin = np.array([geometry.beam_x, geometry.beam_y])
    half = 0.5 * float(band_width)
    centre = origin + unit * radius[:, None]
    inner = origin + unit * (radius - half)[:, None]
    outer = origin + unit * (radius + half)[:, None]
    return RingTrace(q=float(q), centre=centre, inner=inner, outer=outer)
