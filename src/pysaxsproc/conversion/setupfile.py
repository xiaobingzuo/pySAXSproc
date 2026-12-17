"""Setup files for 2-D -> 1-D conversion, compatible with qCalibration.

**Saving** writes what qCalibration's ``pbSaveSetup`` wrote:

* ``<name>.mat`` -- one struct named ``saxs``, ``waxs`` or ``laxs`` by
  detector, with MATLAB's field names: geometry, ``mask``, ``qMap``,
  ``qCMap``, ``qRMap``, ``qArray``, q-bin settings, ``offset``, ``limits``,
  ``absIntCoeff``, sector settings, calibrant;
* ``SetupFiles/<name>_param.txt`` -- a readable dump of the scalar fields;
* ``SetupFiles/<name>_mask.bmp`` -- the mask, display orientation.

It is written in MATLAB's v5 format (``scipy.io.savemat``) rather than
v7.3: MATLAB loads both, and v5 needs no HDF5 struct-encoding tricks.  A
v5 variable is limited to 2 GB, far above an Eiger 9M map (81 MB).

Compatibility notes for files that MATLAB's qCalibration will load:

* ``qRMap`` is written with MATLAB's convention -- 0-based bin index, and
  pixels outside the q range get **0** rather than this code's -1, because
  ``circularavgnew2c.c`` would index memory with -1.  (So MATLAB re-adds
  those pixels to the first bin, as it always did.)
* ``qMode`` for log spacing is written ``'LogQ'``: qCalibration *stores*
  ``'Log'`` but its loader only recognises ``'LogQ'``.
* ``3Log`` (pySAXSproc only) is written as ``qMode = '3Log'``,
  ``qChoice = 6``, ``combQs = [n1 q2 n2 q3 n3]``.  MATLAB uses the saved
  ``qArray``/``qRMap`` as they are, but cannot regenerate them from the mode.
* A sector saved with ``sectorMaskOn = 1`` will be rebuilt by MATLAB's own
  ``genSectorMask``, which selects the wrong region for many angle pairs.

**Loading** applies the geometry (via :mod:`pysaxsproc.io.matfile`), the
conversion settings and the mask.  The stored maps are not used -- they are
recomputed from the geometry -- but they are *compared* with the recomputed
ones, which catches a file whose maps and geometry disagree (and would
catch a reader that mis-orients v7.3 arrays).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

from ..calibration.tilt import TiltGeometry
from ..io.matfile import apply_setup_to_geometry, read_setup_mat
from ..model.constants import CALIBRANT_ORDER
from ..model.settings import ABS_INT_STANDARDS, ConversionSettings
from .masks import write_mask
from .plan import ConversionPlan, resolved_q_limits
from .qbins import MODE_ALIASES, Q_CHOICE

SETUP_SUBFOLDER = "SetupFiles"


def _matlab_mode(mode: str) -> str:
    return "LogQ" if mode == "Log" else mode


def setup_struct(geometry, settings: ConversionSettings, mask: np.ndarray | None,
                 plan: ConversionPlan) -> dict:
    """The MATLAB ``scatt`` struct as a dict of MATLAB field names."""
    q_min, q_max = resolved_q_limits(settings, plan.q_range)
    index = plan.index_map.astype(np.float64)
    index[index < 0] = 0.0
    shape = plan.shape
    if mask is None:
        mask = np.ones(shape)
    beamline = geometry.beamline if geometry.beamline != "unknown" else "12-ID-B, APS"
    calibrant = geometry.calibrant_name or "None"
    standard = settings.abs_int_standard
    return {
        "eng": float(geometry.energy_kev),
        "wavelength": float(geometry.wavelength_a),
        "BeamXY": np.array([[geometry.beam_x, geometry.beam_y]], dtype=float),
        "yaw": float(geometry.yaw_deg),
        "ai": float(geometry.incident_angle_deg),
        "SDD": float(geometry.sdd_mm),
        "SDDrel": float(geometry.sdd_pixels),
        "pSize": float(geometry.pixel_size_mm),
        "row": float(shape[0]),
        "col": float(shape[1]),
        "detector": geometry.detector,
        "isPilatus2m": float(geometry.detector_code),
        "limits": np.array([[settings.limits[0], settings.limits[1]]], dtype=float),
        "offset": float(settings.offset),
        "absIntCoeff": float(settings.abs_int_coeff),
        # pySAXSproc only; MATLAB ignores unknown fields.
        "errorModel": settings.error_model,
        "detectorGain": float(settings.detector_gain),
        "readNoise": float(settings.read_noise),
        "absIntStandard": standard,
        "absIntStandardIndex": float(ABS_INT_STANDARDS.index(standard) + 1
                                     if standard in ABS_INT_STANDARDS else 1),
        "qMode": _matlab_mode(settings.q_mode),
        "qChoice": float(Q_CHOICE.get(settings.q_mode, 2)),
        "qMin": float(q_min),
        "qMax": float(q_max),
        "qNum": float(len(plan.q_array)),
        "combQs": np.array([list(settings.comb)], dtype=float),
        "qArray": np.asarray(plan.q_array, dtype=float).reshape(1, -1),
        "qMap": np.asarray(plan.q_map, dtype=float),
        "qCMap": np.asarray(plan.correction, dtype=float),
        "qRMap": index,
        "mask": (np.asarray(mask) > 0).astype(np.uint8),
        "sectorMaskOn": float(settings.sector_on),
        "sectorA1": float(settings.sector_start),
        "sectorA2": float(settings.sector_end),
        "sectorMaskExclude": float(settings.sector_exclude),
        "sectorMask": np.zeros((0, 0)),
        "arbitraryMaskOn": 0.0,
        "arbitraryMaskExclude": 0.0,
        "arbitraryMask": np.zeros((0, 0)),
        "qStandard": calibrant,
        "qStandardIndex": float(CALIBRANT_ORDER.index(calibrant) + 1
                                if calibrant in CALIBRANT_ORDER else 1),
        "calibrantName": calibrant,
        "calibrantQValues": np.array([list(geometry.calibrant_q_values)], dtype=float)
        if geometry.calibrant_q_values else np.zeros((0, 0)),
        "calibrantImageFile": geometry.calibrant_image_file,
        "calibrantImagePath": geometry.calibrant_image_path,
        "Beamline": beamline,
        "BeamlineIndex": 1.0,
    }


def _param_text(struct: dict) -> str:
    """Readable dump of the scalar and short fields, like MATLAB's ``disp``."""
    lines = []
    width = max(len(key) for key in struct)
    for key, value in struct.items():
        if isinstance(value, np.ndarray):
            if value.size > 10:
                text = f"[{value.shape[0]}x{value.shape[1] if value.ndim > 1 else 1} {value.dtype}]"
            elif value.size == 0:
                text = "[]"
            else:
                text = "[" + " ".join(f"{v:g}" for v in value.reshape(-1)) + "]"
        elif isinstance(value, float):
            text = f"{value:g}"
        else:
            text = f"'{value}'"
        lines.append(f"{key:>{width}}: {text}")
    return "\n".join(lines) + "\n"


def save_setup(path: str, geometry, settings: ConversionSettings,
               mask: np.ndarray | None, plan: ConversionPlan) -> list[str]:
    """Write the setup file and its companions; return every path written."""
    from scipy.io import savemat

    struct = setup_struct(geometry, settings, mask, plan)
    variable = geometry.mat_variable_name
    savemat(path, {variable: struct}, do_compression=True, oned_as="row")

    folder = os.path.join(os.path.dirname(os.path.abspath(path)), SETUP_SUBFOLDER)
    os.makedirs(folder, exist_ok=True)
    stem = os.path.splitext(os.path.basename(path))[0]
    param_path = os.path.join(folder, f"{stem}_param.txt")
    with open(param_path, "w", encoding="utf-8") as handle:
        handle.write(f"% pySAXSproc setup, MATLAB variable '{variable}'\n")
        handle.write(_param_text(struct))
    mask_path = os.path.join(folder, f"{stem}_mask.bmp")
    write_mask(mask_path, struct["mask"])
    return [path, param_path, mask_path]


@dataclass
class LoadedSetup:
    variable: str
    geometry_fields: list[str]
    settings: ConversionSettings
    mask: np.ndarray | None
    shape: tuple[int, int] | None
    #: Largest |q_stored − q_recomputed| over the detector, or None when the
    #: file holds no q map of the right shape.
    q_map_mismatch: float | None = None
    notes: list[str] = field(default_factory=list)


def _float(fields: dict, key: str, default):
    """First element of a field as a finite float, else ``default``.

    Absent fields must give the default, not NaN: ``bool(nan)`` is True, which
    once switched the sector on for files that have no sector fields at all.
    """
    value = fields.get(key)
    if value is None:
        return default
    try:
        array = np.asarray(value, dtype=float).reshape(-1)
    except (TypeError, ValueError):
        return default
    if not array.size or not np.isfinite(array[0]):
        return default
    return float(array[0])


def load_setup(path: str, geometry) -> LoadedSetup:
    """Read a setup file into ``geometry`` and return the rest.

    ``geometry`` (a ScatteringGeometry) is updated in place, as the
    Calibration tab's "Load .mat setup" does.
    """
    variable, fields = read_setup_mat(path)
    applied = apply_setup_to_geometry(fields, geometry)
    notes: list[str] = []

    rows, columns = _float(fields, "row", 0), _float(fields, "col", 0)
    shape = (int(rows), int(columns)) if rows > 0 and columns > 0 else None
    if shape:
        geometry.rows, geometry.columns = shape

    settings = ConversionSettings()
    mode = fields.get("qMode")
    if isinstance(mode, str):
        mode = MODE_ALIASES.get(mode, mode)
        settings.q_mode = mode if mode in Q_CHOICE else "Linear"
    else:
        choice = int(_float(fields, "qChoice", 2))
        settings.q_mode = {v: k for k, v in Q_CHOICE.items()}.get(choice, "Linear")
    settings.q_min = _float(fields, "qMin", 0.0)
    settings.q_max = _float(fields, "qMax", 0.0)
    settings.q_num = int(_float(fields, "qNum", 500))
    settings.q_range_auto = not (settings.q_max > settings.q_min)
    comb = np.asarray(fields.get("combQs", []), dtype=float).reshape(-1)
    if comb.size == 5:
        settings.comb = tuple(float(v) for v in comb)
    settings.offset = _float(fields, "offset", 0.0)
    limits = np.asarray(fields.get("limits", []), dtype=float).reshape(-1)
    if limits.size == 2:
        settings.limits = (float(limits[0]), float(limits[1]))
    settings.abs_int_coeff = _float(fields, "absIntCoeff", 1.0)
    model = fields.get("errorModel")
    if isinstance(model, str) and model in ("SEM", "Poisson", "Poisson + gain"):
        settings.error_model = model
    settings.detector_gain = _float(fields, "detectorGain", 1.0)
    settings.read_noise = _float(fields, "readNoise", 0.0)
    standard = fields.get("absIntStandard")
    if isinstance(standard, str) and standard:
        settings.abs_int_standard = standard
    settings.sector_on = bool(_float(fields, "sectorMaskOn", 0))
    settings.sector_start = _float(fields, "sectorA1", 0.0)
    settings.sector_end = _float(fields, "sectorA2", 90.0)
    settings.sector_exclude = bool(_float(fields, "sectorMaskExclude", 0))
    if settings.sector_on:
        notes.append("sector settings loaded; check the drawn sector, since "
                     "MATLAB's sector mask could select the opposite region")

    mask = fields.get("mask")
    if isinstance(mask, np.ndarray) and mask.ndim == 2 and mask.size:
        mask = (mask > 0).astype(np.float64)
        if shape and mask.shape != shape:
            notes.append(f"mask is {mask.shape} but the detector is {shape}; not loaded")
            mask = None
    else:
        mask = None

    mismatch = None
    stored = fields.get("qMap")
    if (isinstance(stored, np.ndarray) and stored.ndim == 2 and shape
            and stored.shape == shape and "beam_x" in applied):
        from .maps import q_map

        recomputed = q_map(TiltGeometry.from_scattering(geometry), shape)
        mismatch = float(np.nanmax(np.abs(recomputed - stored)))
        if mismatch > 1e-4:
            notes.append(f"the file's stored q map differs from the geometry by up to "
                         f"{mismatch:.2e} 1/Å; maps were recomputed from the geometry")

    return LoadedSetup(variable=variable, geometry_fields=applied, settings=settings,
                       mask=mask, shape=shape, q_map_mismatch=mismatch, notes=notes)
