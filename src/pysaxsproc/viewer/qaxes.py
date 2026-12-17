"""qy / qz axes for the image (SAXSimageviewer's CoordinateAxes, q mode).

SAXSimageviewer, once a setup is loaded (Plugin > Experiment Setup), puts
q_y on the bottom axis and q_z on the left one, with the pixel numbers moved
to the top and right.  MATLAB scales the pixel distance from the beam
centre linearly (``(x - cx) * pxQ``, with ``pxQ`` the q per pixel at the
standard's peak), which drifts at wide angles and ignores the incidence
angle.  Here the axes are exact for the tilted-detector model the rest of
the program uses (:mod:`pysaxsproc.calibration.tilt`), so the tick labels
agree with the cursor's q readout, and alpha_i shifts q_z as in GISAXS.

Geometry (pixel units, sample at the origin, direct beam along +z, y up)::

    pixel (dx, dy) from the beam centre -> (dx, dy cos(yaw), SDDrel + dy sin(yaw))

For grazing incidence the sample surface is tilted up by alpha_i from the
beam, so its normal is ``(0, cos ai, -sin ai)`` and, with ``n`` the unit
vector to the pixel and ``k = 2 pi / lambda``::

    q   = k (n - z_hat)
    q_z = q . normal = k (sin(psi - ai) + sin ai),   psi = elevation of n
    q_y = q . x_hat  = k n_x

q_z = 0 at the direct beam and 2 k sin(ai) at the specular spot; with
ai = 0 both reduce to the transmission-SAXS components.  Each axis is
evaluated along the line through the beam centre: q_y along the beam row,
q_z along the beam column -- as an axis can only carry one number per tick.

All functions take the canvas's **0-based** data coordinates; the geometry's
beam centre is 1-based (MATLAB), hence the ``+ 1``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..model.constants import DETECTORS, energy_to_wavelength


def is_preset_geometry(geometry) -> bool:
    """True while the geometry is only a detector's nominal defaults.

    Opening an image whose size matches a known detector fills in that
    detector's preset beam centre, SDD and yaw -- a guess, not a measured
    setup -- so the q axes wait for a loaded setup, a calibration or an edit.
    """
    preset = DETECTORS.get(geometry.detector)
    if preset is None:
        return False
    return (
        float(geometry.beam_x) == float(preset.beam_x)
        and float(geometry.beam_y) == float(preset.beam_y)
        and float(geometry.sdd_mm) == float(preset.sdd_mm)
        and float(geometry.yaw_deg) == float(preset.yaw_deg)
    )


@dataclass(frozen=True)
class QAxes:
    """Pixel <-> q_y and pixel <-> q_z maps for one geometry."""

    beam_x: float          # 1-based
    beam_y: float          # 1-based
    sdd_px: float
    yaw_deg: float
    alpha_i_deg: float
    wavelength_a: float

    @classmethod
    def from_geometry(cls, geometry) -> "QAxes | None":
        """Build from a ScatteringGeometry, or None if it cannot give q yet."""
        if not (geometry.beam_x and geometry.beam_y):
            return None
        if min(geometry.sdd_mm, geometry.energy_kev, geometry.pixel_size_mm) <= 0:
            return None
        return cls(
            beam_x=float(geometry.beam_x),
            beam_y=float(geometry.beam_y),
            sdd_px=float(geometry.sdd_mm) / float(geometry.pixel_size_mm),
            yaw_deg=float(geometry.yaw_deg),
            alpha_i_deg=float(getattr(geometry, "incident_angle_deg", 0.0)),
            wavelength_a=energy_to_wavelength(float(geometry.energy_kev)),
        )

    @property
    def k(self) -> float:
        return 2.0 * np.pi / self.wavelength_a

    # -- q_y along the beam row --------------------------------------------

    def qy(self, x):
        """q_y (1/Å) at 0-based column ``x``, on the row through the beam."""
        dx = np.asarray(x, dtype=float) + 1.0 - self.beam_x
        return self.k * dx / np.hypot(dx, self.sdd_px)

    def x_of_qy(self, qy):
        """Inverse of :meth:`qy` (0-based column)."""
        s = np.clip(np.asarray(qy, dtype=float) / self.k, -0.999999, 0.999999)
        return self.sdd_px * s / np.sqrt(1.0 - s * s) + self.beam_x - 1.0

    # -- q_z along the beam column -----------------------------------------

    def qz(self, y):
        """q_z (1/Å) at 0-based row ``y`` (rows increase upward on screen)."""
        yaw = np.deg2rad(self.yaw_deg)
        ai = np.deg2rad(self.alpha_i_deg)
        dy = np.asarray(y, dtype=float) + 1.0 - self.beam_y
        psi = np.arctan2(dy * np.cos(yaw), self.sdd_px + dy * np.sin(yaw))
        return self.k * (np.sin(psi - ai) + np.sin(ai))

    def y_of_qz(self, qz):
        """Inverse of :meth:`qz` (0-based row)."""
        yaw = np.deg2rad(self.yaw_deg)
        ai = np.deg2rad(self.alpha_i_deg)
        t = np.clip(np.asarray(qz, dtype=float) / self.k - np.sin(ai), -0.999999, 0.999999)
        psi = ai + np.arcsin(t)
        # Point on the tilted detector line seen at elevation psi.  Past the
        # detector's horizon the denominator changes sign; clamp so tick
        # placement gets a far-away (off-screen) value instead of a wrap.
        denominator = np.maximum(np.cos(psi + yaw), 1e-6)
        return self.sdd_px * np.sin(psi) / denominator + self.beam_y - 1.0
