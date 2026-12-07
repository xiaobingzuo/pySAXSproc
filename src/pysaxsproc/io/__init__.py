"""File input/output: detector images, HDF5 layouts, masks."""

from .beamline import BeamlineLayout, H5Probe, detect_layout, lix_entry
from .images import read_image as read_image_file
from .images import read_mask
from .loader import (
    HDF5_EXTENSIONS,
    SORT_KEYS,
    is_supported,
    list_image_files,
    list_subdirectories,
    load_image,
)
from .matfile import apply_setup_to_geometry, read_setup_mat

__all__ = [
    "apply_setup_to_geometry",
    "read_setup_mat",
    "HDF5_EXTENSIONS",
    "SORT_KEYS",
    "BeamlineLayout",
    "H5Probe",
    "detect_layout",
    "is_supported",
    "list_image_files",
    "list_subdirectories",
    "lix_entry",
    "load_image",
    "read_image_file",
    "read_mask",
]
