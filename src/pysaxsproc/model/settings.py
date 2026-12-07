"""2-D -> 1-D conversion settings -- the non-geometry half of a setup file.

Together with :class:`~pysaxsproc.model.geometry.ScatteringGeometry` and the
session mask, this is everything a MATLAB ``saxs``/``waxs``/``laxs`` setup
file holds that cannot be recomputed.  The q map, correction map and q-index
map are *derived* and live in a conversion plan, not here.

Defaults follow qCalibration's detector initials (``offset = 0``,
``limits = [-1, 1e6]``); the segmented-mode defaults were set by the user
(2026-12-03).
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: Defaults for the segmented q modes (kept here, not in conversion.qbins, so
#: the model package does not import the conversion package).
COMB_DEFAULTS: dict[str, tuple[float, float, float, float, float]] = {
    "CombLinear": (0.00025, 0.1, 0.0005, 0.35, 0.001),   # dq1, q2, dq2, q3, dq3
    "CombLogLinear": (0.1, 100, 0.002, 0.35, 0.005),     # q2, logPts, dq2, q3, dq3
    "3Log": (100, 0.1, 100, 0.5, 50),                    # n1, q2, n2, q3, n3
}


@dataclass
class ConversionSettings:
    # --- q bins (MATLAB qMode, qMin, qMax, qNum, combQs) -------------------
    q_mode: str = "Linear"
    #: When set, q min/max follow the detector's full q range (as
    #: qCalibration filled them in after computing the maps).
    q_range_auto: bool = True
    q_min: float = 0.0
    q_max: float = 0.0
    q_num: int = 500
    #: The five parameters of each segmented mode, kept separately so that
    #: switching modes does not reinterpret one mode's numbers as another's
    #: (MATLAB shared a single ``combQs``).  See ``conversion.qbins``.
    combs: dict[str, tuple[float, float, float, float, float]] = field(
        default_factory=lambda: dict(COMB_DEFAULTS))

    @property
    def comb(self) -> tuple[float, float, float, float, float]:
        """The current mode's parameters (MATLAB ``combQs``)."""
        return tuple(self.combs.get(self.q_mode, (0.0,) * 5))

    @comb.setter
    def comb(self, values) -> None:
        self.combs[self.q_mode] = tuple(float(v) for v in values)

    # --- intensity (MATLAB offset, limits, absIntCoeff, absIntStandard) ----
    offset: float = 0.0
    limits: tuple[float, float] = (-1.0, 1e6)
    abs_int_coeff: float = 1.0
    abs_int_standard: str = "None"
    #: How the error of I(q) is estimated: "SEM" (pixel scatter in the bin,
    #: qCalibration's batch output -- the default) or "Poisson" (photon
    #: counting).  See conversion.integrate.intensity_error.
    error_model: str = "SEM"
    #: For "Poisson + gain": detector gain (ADU per photon) and read noise
    #: (ADU rms).  Measured as described in the README.
    detector_gain: float = 1.0
    read_noise: float = 0.0

    # --- sector (MATLAB sectorMaskOn, sectorA1, sectorA2, sectorMaskExclude)
    sector_on: bool = False
    sector_start: float = 0.0
    sector_end: float = 90.0
    sector_exclude: bool = False

    # --- normalisation and output ----------------------------------------
    #: Divide by the transmitted intensity (It) from the .meta log or the
    #: HDF5 header, when one is found.
    normalize: bool = True
    #: parseMetafile2 ``modeN``: which log line holds It (-1 = photodiode).
    meta_mode: int = -1
    #: Empty = an "Averaged" folder beside each image, qCalibration's default.
    output_folder: str = ""


ABS_INT_STANDARDS: tuple[str, ...] = ("None", "Water", "Glassy Carbon")
