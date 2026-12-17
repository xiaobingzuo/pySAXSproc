"""Reading MATLAB setup / calibration ``.mat`` files.

Existing lab calibrations must stay usable (decided with the user,
2026-12-02), so this reads the files the MATLAB toolkit wrote:

* setup files saved by ``qCalibration.mlapp``: one top-level struct named
  ``saxs``, ``waxs`` or ``laxs`` depending on the detector;
* ``qCalData`` workspace dumps (e.g. ``CMS_SAXS/qCalDataExample.mat``), where
  the same struct sits at ``qCalData.scatt``.

**Both MATLAB file formats are read.**  qCalibration saves setup files with
``save(..., '-v7.3')``, which is HDF5 underneath and which ``scipy.io.loadmat``
cannot open at all; older files and workspace dumps are v5.  :func:`load_mat`
hides the difference and returns structs as plain ``dict``s either way.

This module applies the geometry and calibrant fields
(:func:`apply_setup_to_geometry`).  The conversion fields and the mask are
handled by :mod:`pysaxsproc.conversion.setupfile`, which also writes files.
"""

from __future__ import annotations

import numpy as np

from ..model.constants import DETECTOR_CODES, wavelength_to_energy

#: First bytes of an HDF5 file.  MATLAB v7.3 files put a 512-byte header
#: in front, so the signature is at offset 512 there.
_HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"

#: Struct names in priority order.  MATLAB's loader just took the first
#: variable in the file (``fieldnames(scatt){1}``); preferring the known
#: names makes a file with extra variables load the right one.
SETUP_VARIABLES: tuple[str, ...] = ("saxs", "waxs", "laxs")

#: Alternative spellings seen across the MATLAB apps, first match wins.
#: The viewer and the calibration apps did not always agree on field names.
_ALIASES: dict[str, tuple[str, ...]] = {
    "eng": ("eng", "xeng"),
    "wavelength": ("wavelength", "waveln"),
    "SDD": ("SDD",),
    "yaw": ("yaw", "tiltangle"),
    "pSize": ("pSize", "psize"),
    "BeamXY": ("BeamXY", "center"),      # center: gisaxsleenew's setup files
    "ai": ("ai",),
    "row": ("row",),
    "col": ("col",),
    "isPilatus2m": ("isPilatus2m",),
    "detector": ("detector",),
    "calibrantName": ("calibrantName",),
    "calibrantQValues": ("calibrantQValues",),
    "calibrantImageFile": ("calibrantImageFile",),
    "calibrantImagePath": ("calibrantImagePath",),
}

_DETECTOR_BY_CODE = {code: name for name, code in DETECTOR_CODES.items()}


def is_v73(path: str) -> bool:
    """True for a MATLAB v7.3 (HDF5-based) file."""
    with open(path, "rb") as handle:
        head = handle.read(520)
    return head[512:520] == _HDF5_SIGNATURE or head[:8] == _HDF5_SIGNATURE


def _from_scipy(value):
    """scipy mat_struct -> dict, recursively; everything else unchanged."""
    if hasattr(value, "_fieldnames"):
        return {name: _from_scipy(getattr(value, name)) for name in value._fieldnames}
    return value


def _squeeze(array: np.ndarray):
    """MATLAB arrays are at least 2-D; return scalars and vectors like loadmat's
    ``squeeze_me`` does, so both readers hand back the same shapes."""
    array = np.squeeze(array)
    return array.item() if array.ndim == 0 else array


def _from_h5(node, root):
    """Decode one node of a v7.3 file.

    MATLAB stores arrays column-major, so h5py sees every dimension reversed
    and a transpose restores MATLAB's (row, column) order.  ``char`` arrays
    are uint16 code units; empty arrays are flagged with ``MATLAB_empty`` and
    hold their shape rather than data; cell arrays are object references
    into the file's ``#refs#`` group.
    """
    import h5py

    matlab_class = node.attrs.get("MATLAB_class", b"")
    if isinstance(matlab_class, bytes):
        matlab_class = matlab_class.decode("ascii", errors="replace")

    if isinstance(node, h5py.Group):
        return {key: _from_h5(node[key], root) for key in node.keys() if key != "#refs#"}

    if node.attrs.get("MATLAB_empty", 0):
        return "" if matlab_class == "char" else np.zeros((0, 0))

    data = node[()]
    if matlab_class == "char":
        codes = np.asarray(data, dtype=np.uint16).T.reshape(-1)
        return "".join(map(chr, codes))
    if matlab_class == "cell":
        refs = np.asarray(data).T
        return [_from_h5(root[ref], root) for ref in refs.reshape(-1)]
    array = np.asarray(data)
    if array.ndim >= 2:
        array = array.T
    if matlab_class == "logical":
        array = array.astype(bool)
    return _squeeze(array)


def load_mat(path: str) -> dict:
    """All variables in a ``.mat`` file, v5 or v7.3, with structs as dicts."""
    if is_v73(path):
        import h5py

        with h5py.File(path, "r") as handle:
            return {key: _from_h5(handle[key], handle)
                    for key in handle.keys() if not key.startswith("#")}

    from scipy.io import loadmat  # local: keep io importable without scipy

    contents = loadmat(path, squeeze_me=True, struct_as_record=False)
    return {key: _from_scipy(value) for key, value in contents.items()
            if not key.startswith("__")}


def read_setup_mat(path: str) -> tuple[str, dict]:
    """Load the setup struct from ``path``.

    Returns ``(variable_name, fields)`` where ``fields`` maps MATLAB field
    names to numpy values (scalars squeezed).  Raises ``ValueError`` if the
    file holds no recognisable setup struct.
    """
    variables = load_mat(path)

    for name in SETUP_VARIABLES:
        if isinstance(variables.get(name), dict):
            return name, variables[name]

    q_cal = variables.get("qCalData")
    if isinstance(q_cal, dict) and isinstance(q_cal.get("scatt"), dict):
        return "qCalData.scatt", q_cal["scatt"]

    # Fall back to MATLAB's own rule: the first struct in the file.
    for name, value in variables.items():
        if isinstance(value, dict) and ("BeamXY" in value or "SDD" in value):
            return name, value

    raise ValueError(
        f"{path!r} has no saxs/waxs/laxs or qCalData setup struct "
        f"(variables: {', '.join(variables) or 'none'})."
    )


def _lookup(fields: dict, key: str):
    for alias in _ALIASES[key]:
        if alias in fields:
            value = fields[alias]
            if isinstance(value, np.ndarray) and value.size == 0:
                continue
            return value
    return None


def _as_float(value) -> float | None:
    """First element as a finite float, or None (absent, empty, NaN, text)."""
    if value is None:
        return None
    try:
        number = float(np.asarray(value, dtype=float).reshape(-1)[0])
    except (TypeError, ValueError, IndexError):
        return None
    return number if np.isfinite(number) else None


def apply_setup_to_geometry(fields: dict, geometry) -> list[str]:
    """Copy the geometry and calibrant fields of a setup struct into ``geometry``.

    Returns the Python attribute names that were set, so the caller can say
    what was (and was not) found.  Fields absent from the file leave the
    geometry unchanged.
    """
    applied: list[str] = []

    def set_float(attribute: str, key: str) -> None:
        value = _as_float(_lookup(fields, key))
        if value is not None and np.isfinite(value):
            setattr(geometry, attribute, value)
            applied.append(attribute)

    beam = _lookup(fields, "BeamXY")
    if beam is not None:
        beam = np.asarray(beam, dtype=float).reshape(-1)
        if beam.size >= 2:
            # Stored as [x, y], 1-based, in the flipped (display) frame --
            # the same convention ScatteringGeometry uses, so no conversion.
            geometry.beam_x, geometry.beam_y = float(beam[0]), float(beam[1])
            applied += ["beam_x", "beam_y"]

    set_float("sdd_mm", "SDD")
    set_float("yaw_deg", "yaw")
    set_float("pixel_size_mm", "pSize")
    set_float("incident_angle_deg", "ai")

    energy = _as_float(_lookup(fields, "eng"))
    if energy is None or energy <= 0:
        wavelength = _as_float(_lookup(fields, "wavelength"))
        if wavelength:
            energy = wavelength_to_energy(wavelength)
    if energy and energy > 0:
        geometry.energy_kev = energy
        applied.append("energy_kev")

    detector = _lookup(fields, "detector")
    code = _as_float(_lookup(fields, "isPilatus2m"))
    if isinstance(detector, str) and detector in DETECTOR_CODES:
        geometry.detector = detector
        applied.append("detector")
    elif code is not None and int(code) in _DETECTOR_BY_CODE:
        geometry.detector = _DETECTOR_BY_CODE[int(code)]
        applied.append("detector")

    name = _lookup(fields, "calibrantName")
    if isinstance(name, str):
        geometry.calibrant_name = name
        applied.append("calibrant_name")
    q_values = _lookup(fields, "calibrantQValues")
    if q_values is not None:
        geometry.calibrant_q_values = tuple(
            float(q) for q in np.asarray(q_values, dtype=float).reshape(-1)
        )
        applied.append("calibrant_q_values")
    for attribute, key in (
        ("calibrant_image_file", "calibrantImageFile"),
        ("calibrant_image_path", "calibrantImagePath"),
    ):
        value = _lookup(fields, key)
        if isinstance(value, str):
            setattr(geometry, attribute, value)
            applied.append(attribute)

    return applied
