"""Shared data model (replaces the MATLAB ``saxs`` / ``qCalData`` structs)."""

from .constants import (
    AGBEH_Q1,
    BEAMLINES,
    CALIBRANT_ORDER,
    CALIBRANT_STANDARDS,
    DETECTOR_BY_MAX_DIMENSION,
    DETECTOR_CODES,
    DETECTORS,
    HC_KEV_ANGSTROM,
    MAT_VARIABLE_BY_CODE,
    CalibrantStandard,
    DetectorPreset,
    energy_to_wavelength,
    identify_detector,
    wavelength_to_energy,
)
from .geometry import (
    MATLAB_FIELD_MAP,
    UNMODELLED_MATLAB_FIELDS,
    ImageOperation,
    ScatteringGeometry,
)
from .settings import ABS_INT_STANDARDS, ConversionSettings
from .session import (
    EVENT_CONVERSION_CHANGED,
    EVENT_FRAME_CHANGED,
    EVENT_GEOMETRY_CHANGED,
    EVENT_IMAGE_LOADED,
    EVENT_MASK_CHANGED,
    LoadedImage,
    Session,
)

__all__ = [
    "ABS_INT_STANDARDS",
    "ConversionSettings",
    "EVENT_CONVERSION_CHANGED",
    "AGBEH_Q1",
    "BEAMLINES",
    "CALIBRANT_ORDER",
    "CALIBRANT_STANDARDS",
    "DETECTORS",
    "DETECTOR_BY_MAX_DIMENSION",
    "DETECTOR_CODES",
    "EVENT_FRAME_CHANGED",
    "EVENT_GEOMETRY_CHANGED",
    "EVENT_IMAGE_LOADED",
    "EVENT_MASK_CHANGED",
    "HC_KEV_ANGSTROM",
    "MATLAB_FIELD_MAP",
    "MAT_VARIABLE_BY_CODE",
    "UNMODELLED_MATLAB_FIELDS",
    "CalibrantStandard",
    "DetectorPreset",
    "ImageOperation",
    "LoadedImage",
    "ScatteringGeometry",
    "Session",
    "energy_to_wavelength",
    "identify_detector",
    "wavelength_to_energy",
]
