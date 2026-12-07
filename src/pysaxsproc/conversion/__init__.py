"""2-D -> 1-D conversion (Phase 3, replaces ``qCalibration.mlapp``) and masks.

Everything importable from here is Qt-free.  The GUI lives in
:mod:`pysaxsproc.conversion.panel` (2D→1D tab) and
:mod:`pysaxsproc.conversion.mask_panel` (Mask tab).
"""

from .integrate import Profile, ScaledProfile, azimuthal_average, scale_profile
from .maps import correction_map, q_index_map, q_map, sector_mask
from .metadata import ImageMetadata, find_metadata, meta_file_for, parse_meta_file
from .plan import ConversionPlan, build_plan, resolved_q_limits
from .qbins import Q_CHOICE, Q_MODES, QArrayError, make_q_array, pixel_bin_count
from .run import (
    ConversionResult,
    convert_file,
    convert_frame,
    convert_loaded,
    output_path_for,
    write_dat,
)
from .setupfile import LoadedSetup, load_setup, save_setup, setup_struct

__all__ = [
    "Q_CHOICE",
    "Q_MODES",
    "ConversionPlan",
    "ConversionResult",
    "ImageMetadata",
    "LoadedSetup",
    "Profile",
    "QArrayError",
    "ScaledProfile",
    "azimuthal_average",
    "build_plan",
    "convert_file",
    "convert_frame",
    "convert_loaded",
    "correction_map",
    "find_metadata",
    "load_setup",
    "make_q_array",
    "meta_file_for",
    "output_path_for",
    "parse_meta_file",
    "pixel_bin_count",
    "q_index_map",
    "q_map",
    "resolved_q_limits",
    "save_setup",
    "scale_profile",
    "sector_mask",
    "setup_struct",
    "write_dat",
]
