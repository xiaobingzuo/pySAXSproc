"""What the Viewer's Image panel says about the current image -- Qt-free.

Values come from where the 2D → 1D conversion also looks:

* the HDF5 header (APS 12-ID): ``Sample_Time`` (qCalibration writes it as
  "Data Collection Time"), ``ExposureTime``, ``It_flux`` (or ``It_phd`` on
  12-ID-C), ``monoE`` / ``Wavelength``, ``Beam_x_pixel`` / ``Beam_y_pixel``,
  ``SDD``, ``UserName``, ``ESAFNumber``;
* the ``../Log/L<name>.meta`` file beside a TIFF (``parseMetafile2.m``):
  date, exposure, photodiode (It), energy.

Each value says where it came from, and a field that neither source has is
shown as "—" rather than guessed.  Beam centre and SDD are shown from the
calibration in use (Calibration tab or loaded setup) *and* from the file
header when it has them: the header values are what the beamline software
wrote at collection time, and comparing the two is a quick sanity check.
(Header beam pixels are shown exactly as stored; whether they use the
flipped display rows is beamline-specific.)
"""

from __future__ import annotations

import datetime as _dt
import os

import numpy as np

from ..conversion.metadata import meta_file_for, parse_meta_file
from ..model.constants import wavelength_to_energy

MISSING = "—"


def _number(value) -> float | None:
    try:
        number = float(np.asarray(value, dtype=float).reshape(-1)[0])
    except (TypeError, ValueError, IndexError):
        return None
    return number if np.isfinite(number) else None


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, np.ndarray):
        if value.size != 1:
            return None
        value = value.reshape(-1)[0]
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
    text = str(value).strip()
    return text or None


def _g(value: float) -> str:
    return f"{value:.6g}"


def image_info(image, geometry) -> list[tuple[str, str]]:
    """``(label, value)`` rows for the Image panel, in display order."""
    header = image.metadata or {}
    meta = None
    if image.path and os.path.isfile(meta_file_for(image.path)):
        try:
            meta = parse_meta_file(meta_file_for(image.path))
        except OSError:
            meta = None

    rows: list[tuple[str, str]] = []
    frame_rows, frame_columns = image.frame_shape
    size = f"{frame_columns} × {frame_rows} px"
    if image.n_frames > 1:
        size += f", {image.n_frames} frames"
    rows.append(("Size", size))
    rows.append(("Detector", geometry.detector))
    rows.append(("Beamline", image.beamline))
    if image.h5_entry:
        rows.append(("HDF5 entry", image.h5_entry))

    # Collection time
    collected = _text(header.get("Sample_Time"))
    if collected:
        rows.append(("Collection time", collected))
    elif meta is not None and meta.date:
        rows.append(("Collection time", f"{meta.date} (log)"))
    elif image.path and os.path.isfile(image.path):
        stamp = _dt.datetime.fromtimestamp(os.path.getmtime(image.path))
        rows.append(("Collection time", f"{stamp:%Y-%m-%d %H:%M:%S} (file time)"))
    else:
        rows.append(("Collection time", MISSING))

    # Exposure time
    exposure = _number(header.get("ExposureTime"))
    if exposure is None and meta is not None:
        exposure = meta.exposure_s
    rows.append(("Exposure time", f"{_g(exposure)} s" if exposure is not None else MISSING))

    # Transmitted flux
    flux, source = _number(header.get("It_flux")), "header"
    if flux is None:
        flux = _number(header.get("It_phd"))
    if flux is None and meta is not None and meta.transmitted is not None:
        flux, source = meta.transmitted, "log"
    rows.append(("Transmitted flux (It)", f"{_g(flux)} ({source})" if flux is not None else MISSING))

    # X-ray energy
    energy, source = _number(header.get("monoE")), "header"
    if energy is None:
        wavelength = _number(header.get("Wavelength"))
        energy = wavelength_to_energy(wavelength) if wavelength else None
    if energy is None and meta is not None and meta.energy_kev:
        energy, source = meta.energy_kev, "log"
    if energy is None and geometry.energy_kev:
        energy, source = geometry.energy_kev, "setup"
    rows.append(("X-ray energy", f"{_g(energy)} keV ({source})" if energy else MISSING))

    # Beam centre and SDD: calibration in use, and the file header's.
    calibrated = bool(geometry.beam_x and geometry.beam_y)
    header_x, header_y = _number(header.get("Beam_x_pixel")), _number(header.get("Beam_y_pixel"))
    beam = []
    if calibrated:
        beam.append(f"({geometry.beam_x:.2f}, {geometry.beam_y:.2f}) calibration")
    if header_x is not None and header_y is not None:
        beam.append(f"({header_x:.2f}, {header_y:.2f}) header")
    rows.append(("Beam centre (px)", "<br>".join(beam) if beam else MISSING))
    sdd = []
    if calibrated and geometry.sdd_mm:
        sdd.append(f"{geometry.sdd_mm:.2f} mm calibration")
    header_sdd = _number(header.get("SDD"))
    if header_sdd is not None:
        sdd.append(f"{header_sdd:.2f} mm header")
    rows.append(("SDD", "<br>".join(sdd) if sdd else MISSING))

    rows.append(("User name", _text(header.get("UserName")) or MISSING))
    rows.append(("ESAF number", _text(header.get("ESAFNumber")) or MISSING))
    return rows


def info_html(image, geometry) -> str:
    """The rows as a compact two-column HTML table for a QLabel."""
    # Multi-line values (calibration and header) put one source per line,
    # which keeps the panel narrow.
    cells = "".join(
        f"<tr><td style='color:#555; padding-right:6px' valign='top'>{label}</td>"
        f"<td>{value}</td></tr>"
        for label, value in image_info(image, geometry)
    )
    return f"<b>{image.name}</b><table cellspacing='0' cellpadding='1'>{cells}</table>"
