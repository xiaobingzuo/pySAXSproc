"""Per-image beam intensity, energy and exposure, for normalisation.

Two sources, tried in qCalibration's order:

1. A ``.meta`` log file (``parseMetafile2.m``).  For an image
   ``<root>/SAXS/S00123.tif`` it is ``<root>/Log/L00123.meta`` -- the
   image's first letter replaced by ``L``, in a ``Log`` folder beside the
   image's folder.
2. The image's own HDF5 header (APS 12-ID): ``It_flux``, ``Io_flux``,
   ``ExposureTime``, ``monoE``.

``transmitted`` is what the intensities are divided by (MATLAB's ``phd``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class ImageMetadata:
    transmitted: float | None = None   # It / photodiode -- the normaliser
    incident: float | None = None      # I0 / IC1
    energy_kev: float | None = None
    exposure_s: float | None = None
    date: str = ""
    data_directory: str = ""
    source: str = "none"               # "meta file", "HDF5 header" or "none"


def meta_file_for(image_path: str) -> str:
    """Where qCalibration looks for an image's ``.meta`` log."""
    folder, name = os.path.split(os.path.abspath(image_path))
    stem = os.path.splitext(name)[0]
    return os.path.join(os.path.dirname(folder), "Log", f"L{stem[1:]}.meta")


def _number(text: str) -> float | None:
    try:
        return float(text.strip().split()[0])
    except (ValueError, IndexError):
        return None


#: Which line holds the transmitted intensity, per parseMetafile2 ``modeN``.
TRANSMITTED_KEYS: dict[int, str] = {
    -1: "% photodiode :",
    0: "% SAXSBS :",
    1: "% GISAXSBS :",
    2: "% GIWAXSBS :",
    3: "% CenterBS :",
}


def parse_meta_file(path: str, mode: int = -1) -> ImageMetadata:
    """Port of ``parseMetafile2``.

    Like MATLAB: a zero photodiode or I0 reading becomes 1, and when both
    the actual and the set exposure time are present the intensities are
    rescaled by ``set / actual`` (a frame that ran long is scaled down).
    MATLAB's photodiode match is case-insensitive; the others are not.
    """
    info = ImageMetadata(source="meta file")
    transmitted_key = TRANSMITTED_KEYS.get(mode, TRANSMITTED_KEYS[-1])
    set_exposure = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            lower = line.lower()
            is_transmitted = (
                lower.startswith(transmitted_key.lower())
                if mode == -1
                else line.startswith(transmitted_key)
            )
            if line.startswith("% Date:"):
                info.date = line[7:].strip()
            elif line.startswith("% Data Direct"):
                info.data_directory = line.split(":", 1)[-1].strip()
            elif line.startswith("% IC1 :") or line.startswith("% I0 :"):
                value = _number(line.split(":", 1)[1])
                if value is not None:
                    info.incident = value if value != 0 else 1.0
            elif is_transmitted:
                value = _number(line.split(":", 1)[1])
                if value is not None:
                    info.transmitted = value if value != 0 else 1.0
            elif line.startswith("% X-ray Energy"):
                info.energy_kev = _number(line.split(":", 1)[1]) if ":" in line else None
            elif lower.startswith("% set exposure time"):
                set_exposure = _number(line.split(":", 1)[1]) if ":" in line else None
            elif lower.startswith("% exposure time"):
                info.exposure_s = _number(line.split(":", 1)[1]) if ":" in line else None

    if info.exposure_s and set_exposure and info.exposure_s > 0 and set_exposure > 0:
        ratio = set_exposure / info.exposure_s
        if info.transmitted is not None:
            info.transmitted *= ratio
        if info.incident is not None:
            info.incident *= ratio
    return info


def from_hdf5_header(metadata: dict) -> ImageMetadata | None:
    """Normalisation values from an APS 12-ID HDF5 header, if present."""
    if "It_flux" not in metadata:
        return None

    def value(key):
        try:
            return float(metadata[key])
        except (KeyError, TypeError, ValueError):
            return None

    return ImageMetadata(
        transmitted=value("It_flux"),
        incident=value("Io_flux"),
        energy_kev=value("monoE"),
        exposure_s=value("ExposureTime"),
        source="HDF5 header",
    )


def find_metadata(image_path: str, header: dict | None = None, mode: int = -1) -> ImageMetadata:
    """The ``.meta`` file if it exists, else the HDF5 header, else nothing."""
    meta_path = meta_file_for(image_path)
    if os.path.isfile(meta_path):
        return parse_meta_file(meta_path, mode)
    from_header = from_hdf5_header(header or {})
    return from_header if from_header is not None else ImageMetadata()
