"""Scattering geometry -- the Python replacement for the MATLAB ``saxs`` struct.

In the MATLAB toolkit the same loosely-typed struct travels under three names:

* ``saxs``              -- inside SAXSimageviewer, stored as figure UserData
* ``qCalData.scatt``    -- inside detQCalib / qCalibration
* ``saxs``/``waxs``/``laxs`` -- as the top-level variable of a saved ``.mat``

The three MATLAB apps stayed in sync by reading and writing these through the
MATLAB base workspace (``getgihandle``/``setgihandle``, ``assignin``).  Here
there is exactly one :class:`ScatteringGeometry` instance owned by the session,
and the three GUI panels hold a reference to it.

Field naming
------------
Python attributes use snake_case, but :data:`MATLAB_FIELD_MAP` records the
original MATLAB field name for every attribute that appears in saved ``.mat``
files.  Keep that map accurate: it is what makes existing lab calibration files
loadable.  Attributes with no MATLAB counterpart are simply absent from the map.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any

import numpy as np

from .constants import (
    DETECTORS,
    DETECTOR_CODES,
    MAT_VARIABLE_BY_CODE,
    energy_to_wavelength,
)


@dataclass
class ImageOperation:
    """Orientation fixes applied right after an image is read.

    Mirrors MATLAB ``saxs.imgoperation``.  Applied in the MATLAB order:
    left-right flip, then transpose, then up-down flip (see
    ``SAXSimageviewer.m`` ``loadImage``).  The order matters -- transpose does
    not commute with the flips.
    """

    left_right: bool = False
    transpose: bool = False
    up_down: bool = False

    def apply(self, image: np.ndarray) -> np.ndarray:
        """Apply the enabled operations to a 2-D image, in MATLAB's order."""
        if self.left_right:
            image = np.fliplr(image)
        if self.transpose:
            image = image.T
        if self.up_down:
            image = np.flipud(image)
        return image


@dataclass
class ScatteringGeometry:
    """Detector geometry plus the derived maps used for 2-D -> 1-D conversion.

    Only the geometry fields are populated in Phase 1 (the viewer).  The map
    and mask fields are placeholders that Phases 2 and 3 will fill in; they are
    declared here so the shared-state contract is visible in one place.
    """

    # --- beam / detector geometry -----------------------------------------
    #: 13.3 keV: the APS 12-ID default in detQCalib's and qCalibration's
    #: energy fields, and the energy of the MATLAB example session.
    energy_kev: float = 13.3
    beam_x: float = 0.0           # MATLAB BeamXY(1), pixels, 1-based
    beam_y: float = 0.0           # MATLAB BeamXY(2), pixels, 1-based
    sdd_mm: float = 2000.0
    yaw_deg: float = 0.0
    #: GISAXS incidence angle alpha_i (MATLAB gisaxsleenew's ``ai``).  Used
    #: only for the Viewer's q_z axis; transmission SAXS leaves it at 0.
    incident_angle_deg: float = 0.0
    pixel_size_mm: float = 0.075
    rows: int = 0
    columns: int = 0
    detector: str = "Other"

    # --- calibrant ---------------------------------------------------------
    calibrant_name: str = "None"
    calibrant_q_values: tuple[float, ...] = ()
    calibrant_image_file: str = ""
    calibrant_image_path: str = ""

    # --- acquisition / beamline -------------------------------------------
    beamline: str = "unknown"

    # --- viewer display offset ---------------------------------------------
    # Subtracted from the displayed frame only (Viewer › Corrections).  The
    # offset used for 2-D -> 1-D conversion is ConversionSettings.offset; the
    # q maps, q bins, limits and absolute-intensity settings are in
    # pysaxsproc.model.settings and pysaxsproc.conversion.
    offset: float = 0.0

    @property
    def wavelength_a(self) -> float:
        """Angstrom.  MATLAB stores this redundantly as ``wavelength``."""
        return energy_to_wavelength(self.energy_kev)

    @property
    def sdd_pixels(self) -> float:
        """MATLAB ``SDDrel`` -- sample-detector distance in pixel units."""
        return self.sdd_mm / self.pixel_size_mm

    @property
    def detector_code(self) -> int:
        """MATLAB ``isPilatus2m``."""
        return DETECTOR_CODES.get(self.detector, -1)

    @property
    def mat_variable_name(self) -> str:
        return MAT_VARIABLE_BY_CODE.get(self.detector_code, "saxs")

    def apply_detector_preset(self, name: str) -> None:
        """Load a known detector's defaults, as detQCalib's radio buttons do."""
        preset = DETECTORS.get(name)
        if preset is None:
            self.detector = "Other"
            return
        self.detector = preset.name
        self.pixel_size_mm = preset.pixel_size_mm
        self.beam_x = preset.beam_x
        self.beam_y = preset.beam_y
        self.yaw_deg = preset.yaw_deg
        self.sdd_mm = preset.sdd_mm
        self.columns = preset.columns
        self.rows = preset.rows


#: Python attribute -> MATLAB struct field, for ``.mat`` interoperability.
#: Extend this as Phase 2/3 fields become real.  A missing entry means the
#: attribute is Python-only and is not written to ``.mat``.
MATLAB_FIELD_MAP: dict[str, str] = {
    "energy_kev": "eng",
    "sdd_mm": "SDD",
    "yaw_deg": "yaw",
    "incident_angle_deg": "ai",
    "pixel_size_mm": "pSize",
    "rows": "row",
    "columns": "col",
    "detector": "detector",
    "calibrant_name": "calibrantName",
    "calibrant_q_values": "calibrantQValues",
    "calibrant_image_file": "calibrantImageFile",
    "calibrant_image_path": "calibrantImagePath",
    "beamline": "Beamline",
    # beam_x/beam_y are packed into the 2-element MATLAB field ``BeamXY``
    # and so are handled specially by the .mat reader/writer, not here.
    # Conversion fields (qMode, limits, absIntCoeff, sector...) are mapped in
    # pysaxsproc.conversion.setupfile, which reads and writes whole files.
}

#: MATLAB fields deliberately not carried over.  ``arbitraryMask*`` was
#: qCalibration's one-polygon ROI; the Mask tab's editable mask replaces it
#: (and saved files always held it empty).  ``sectorMask`` was likewise saved
#: empty and regenerated from the angles.
UNMODELLED_MATLAB_FIELDS: tuple[str, ...] = (
    "arbitraryMask", "arbitraryMaskOn", "arbitraryMaskExclude", "sectorMask",
    "qStandardIndex", "BeamlineIndex",
)
