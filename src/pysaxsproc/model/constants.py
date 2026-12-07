"""Physical constants and detector/calibrant reference data.

All values in this module were transcribed from the MATLAB sources so that
pySAXSproc reproduces the legacy behaviour exactly.  Provenance is noted per
item -- do not "clean up" these numbers without checking the MATLAB source,
several of them are re-calibrated lab values rather than textbook constants.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Physics
# ---------------------------------------------------------------------------

#: h*c in keV*Angstrom.  MATLAB ``eng2wlen.m`` / ``eng2wl.m`` use 12.398.
#: The legacy partial Python port used 12.398418746.  We keep the more precise
#: value; the difference is ~1.5e-5 relative, far below calibration precision.
HC_KEV_ANGSTROM = 12.398418746


def energy_to_wavelength(energy_kev: float) -> float:
    """keV -> Angstrom.  Port of MATLAB ``eng2wlen``."""
    return HC_KEV_ANGSTROM / energy_kev


def wavelength_to_energy(wavelength_a: float) -> float:
    """Angstrom -> keV.  Port of MATLAB ``wlen2eng``."""
    return HC_KEV_ANGSTROM / wavelength_a


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DetectorPreset:
    """Default geometry for a known detector.

    Transcribed from ``detQCalib.mlapp`` ``updateDetectorSetting``, where the
    values arrive as a bare 12-element ``detParam`` array::

        detParam = [pixelSize BeamX BeamY Yaw SDD Col Row
                    bandwidth dBeamX dBeamY dYaw dSDD]

    ``code`` is the MATLAB ``isPilatus2m`` integer, which despite its name is a
    detector-type enum.  It is written into saved ``.mat`` calibration files and
    decides whether the top-level MATLAB variable is named ``saxs``, ``waxs`` or
    ``laxs``, so it must be preserved for file compatibility.
    """

    name: str
    code: int
    pixel_size_mm: float
    beam_x: float
    beam_y: float
    yaw_deg: float
    sdd_mm: float
    columns: int
    rows: int
    band_width: float
    d_beam_x: float
    d_beam_y: float
    d_yaw: float
    d_sdd: float
    default_standard: str
    mask_file: str | None = None

    @property
    def mat_variable_name(self) -> str:
        """Top-level variable name used when saving a ``.mat`` setup file.

        From ``qCalibration.mlapp`` ``pbSaveSetup_Callback``.
        """
        return MAT_VARIABLE_BY_CODE.get(self.code, "saxs")


#: ``isPilatus2m`` enum from detQCalib's ``dets`` struct.
DETECTOR_CODES: dict[str, int] = {
    "Pilatus300K": 0,
    "Pilatus2M": 1,
    "PEXRpad": 2,
    "Pilatus900K": 3,
    "Eiger9M": 4,
    "Other": -1,
}

#: Which MATLAB variable name a detector's setup ``.mat`` file uses.
MAT_VARIABLE_BY_CODE: dict[int, str] = {
    1: "saxs",   # Pilatus2M
    4: "saxs",   # Eiger9M
    -1: "saxs",  # Other
    0: "waxs",   # Pilatus300K
    3: "waxs",   # Pilatus900K
    2: "laxs",   # PEXRpad
}


DETECTORS: dict[str, DetectorPreset] = {
    "Eiger9M": DetectorPreset(
        name="Eiger9M", code=4,
        pixel_size_mm=0.075, beam_x=1433, beam_y=203, yaw_deg=0.0, sdd_mm=2000,
        columns=3108, rows=3262,
        band_width=50, d_beam_x=50, d_beam_y=50, d_yaw=0.0, d_sdd=50,
        default_standard="Agbeh_SAXS", mask_file="Eiger9M_goodpix.bmp",
    ),
    "Pilatus2M": DetectorPreset(
        name="Pilatus2M", code=1,
        pixel_size_mm=0.172, beam_x=1330, beam_y=1600, yaw_deg=0.0, sdd_mm=7500,
        columns=1475, rows=1679,
        band_width=30, d_beam_x=30, d_beam_y=30, d_yaw=0.0, d_sdd=50,
        default_standard="Agbeh_SAXS", mask_file="Pilatus2M_goodpix.bmp",
    ),
    "Pilatus300K": DetectorPreset(
        name="Pilatus300K", code=0,
        pixel_size_mm=0.172, beam_x=236, beam_y=920, yaw_deg=15.0, sdd_mm=420,
        columns=487, rows=619,
        band_width=20, d_beam_x=30, d_beam_y=30, d_yaw=2.0, d_sdd=50,
        default_standard="Agbeh_WAXS", mask_file="Pilatus300K_goodpix.bmp",
    ),
    "Pilatus900K": DetectorPreset(
        name="Pilatus900K", code=3,
        pixel_size_mm=0.172, beam_x=356, beam_y=95, yaw_deg=0.0, sdd_mm=470,
        columns=981, rows=1043,
        band_width=20, d_beam_x=30, d_beam_y=30, d_yaw=2.0, d_sdd=50,
        default_standard="Agbeh_WAXS2", mask_file="Pilatus900K_goodpix.bmp",
    ),
    "PEXRpad": DetectorPreset(
        name="PEXRpad", code=2,
        pixel_size_mm=0.100, beam_x=2112, beam_y=135, yaw_deg=0.0, sdd_mm=187,
        columns=4320, rows=4318,
        band_width=50, d_beam_x=50, d_beam_y=50, d_yaw=0.5, d_sdd=50,
        default_standard="CeO2", mask_file=None,
    ),
}


#: Detector identification by largest image dimension.
#: From ``detQCalib.mlapp`` ``loadImageFile``, which switches on
#: ``max(saxs.imgsize)``.  Note PEXRpad is 4318x4320, so its key is the
#: *column* count, not the row count -- hence "max", not "rows".
DETECTOR_BY_MAX_DIMENSION: dict[int, str] = {
    619: "Pilatus300K",
    1043: "Pilatus900K",
    1679: "Pilatus2M",
    3262: "Eiger9M",
    4320: "PEXRpad",
}


def identify_detector(shape: tuple[int, int]) -> str:
    """Guess detector name from an image shape, mirroring detQCalib.

    Returns ``"Other"`` when the size matches no known detector.
    """
    return DETECTOR_BY_MAX_DIMENSION.get(max(shape), "Other")


# ---------------------------------------------------------------------------
# Calibrant standards
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CalibrantStandard:
    """Known ring positions of a calibration standard.

    ``q_values`` are in 1/Angstrom.  ``enabled`` marks which rings detQCalib
    ticks by default -- some rings are deliberately excluded because they are
    weak or overlap detector gaps.
    """

    name: str
    q_values: tuple[float, ...]
    enabled: tuple[bool, ...]

    def active_q(self) -> tuple[float, ...]:
        return tuple(q for q, on in zip(self.q_values, self.enabled) if on)


def _all_on(n: int, off: tuple[int, ...] = ()) -> tuple[bool, ...]:
    """Helper: n rings enabled, except the 1-based indices in ``off``."""
    return tuple(i + 1 not in off for i in range(n))


#: Silver behenate first-order spacing, 1/Angstrom.  detQCalib builds the
#: Agbeh_SAXS series as integer multiples of this value.
AGBEH_Q1 = 0.10763

CALIBRANT_STANDARDS: dict[str, CalibrantStandard] = {
    "None": CalibrantStandard("None", (), ()),
    "Agbeh_SAXS": CalibrantStandard(
        "Agbeh_SAXS",
        tuple(AGBEH_Q1 * k for k in range(1, 10)),
        _all_on(9, off=(9,)),
    ),
    # Re-calibrated June 2022 per comments in detQCalib.mlapp.  Ring 6 is
    # unticked by default there.
    "Agbeh_WAXS": CalibrantStandard(
        "Agbeh_WAXS",
        (0.86104, 0.96867, 1.07630, 1.18393, 1.29156,
         1.38497, 1.63480, 1.80918, 2.37005),
        _all_on(9, off=(6,)),
    ),
    "CeO2": CalibrantStandard(
        "CeO2",
        (2.0112, 2.3224, 3.2843, 3.8512, 4.0225, 4.6447, 5.0615, 5.1930),
        _all_on(8),
    ),
    "Agbeh_PE": CalibrantStandard(
        "Agbeh_PE",
        (0.53815, 0.64578, 0.75341, 0.86104, 0.96867,
         1.0763, 1.63480, 1.80918, 2.37005),
        _all_on(9),
    ),
    "Agbeh_WAXS2": CalibrantStandard(
        "Agbeh_WAXS2",
        (0.43052, 0.53815, 0.64578, 0.75341, 0.86104,
         1.38497, 1.63480, 1.80918, 2.37005),
        _all_on(9, off=(6,)),
    ),
}

#: Order shown in the UI dropdown (matches detQCalib's StandardDropDown.Items).
CALIBRANT_ORDER: tuple[str, ...] = (
    "None", "Agbeh_SAXS", "Agbeh_WAXS", "CeO2", "Agbeh_PE", "Agbeh_WAXS2",
)


# ---------------------------------------------------------------------------
# Beamlines
# ---------------------------------------------------------------------------

#: Beamline identifiers used by the HDF5 loader, from SAXSimageviewer.m.
BEAMLINES: tuple[str, ...] = (
    "12-ID-B", "12-ID-C", "12-ID", "dp", "NSLSII-LiX", "NSLSII-LiX-WAXS",
    "unknown",
)
