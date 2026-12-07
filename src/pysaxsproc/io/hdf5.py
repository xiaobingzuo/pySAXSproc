"""HDF5 reading, including APS 12-ID metadata extraction.

``h5py`` is imported lazily so that the rest of the package (and its tests)
work in environments where h5py is not installed.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .beamline import BeamlineLayout, H5Probe, detect_layout, lix_entry


def _require_h5py():
    try:
        import h5py  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise ImportError(
            "Reading HDF5 files requires h5py.  Install it with "
            "`pip install h5py`."
        ) from exc
    return h5py


class H5pyProbe(H5Probe):
    """:class:`~pysaxsproc.io.beamline.H5Probe` backed by an open h5py File."""

    def __init__(self, handle: Any) -> None:
        self._h = handle

    def has_dataset(self, path: str) -> bool:
        try:
            return path in self._h
        except (KeyError, TypeError, ValueError):
            return False

    def read_string(self, path: str) -> str | None:
        try:
            value = self._h[path][()]
        except (KeyError, TypeError, ValueError):
            return None
        return _to_text(value)

    def read_attribute(self, path: str, name: str) -> object | None:
        try:
            return self._h[path].attrs[name]
        except (KeyError, TypeError, ValueError):
            return None

    def top_level_groups(self) -> list[str]:
        h5py = _require_h5py()
        return [
            key for key in self._h.keys()
            if isinstance(self._h[key], h5py.Group)
        ]


def _to_text(value: Any) -> str | None:
    """Coerce an HDF5 scalar/array string into a plain str."""
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    if isinstance(value, np.ndarray):
        if value.size == 0:
            return None
        return _to_text(value.reshape(-1)[0])
    if isinstance(value, (list, tuple)):
        return _to_text(value[0]) if value else None
    return str(value)


#: Metadata datasets read from APS 12-ID files, from ``readHdf5.m``.
#: Keyed by beamline substring; the loader reads whichever are present and
#: silently skips the rest (MATLAB warns per missing field).
METADATA_KEYS_12IDB = (
    "AbsIntCoeff", "AbsInt_Standard", "Q_Standard", "Beam_x_pixel",
    "Beam_y_pixel", "monoE", "EnergyThres1", "ExposureTime", "Wavelength",
    "Sample_Time", "SDD", "hexH", "hexV", "UserName", "GUPNumber",
    "ESAFNumber",
)
METADATA_KEYS_12IDC = (
    "It_phd", "IC1_phd", "AbsIntCoeff", "AbsInt_Standard", "Q_Standard",
    "Beam_x_pixel", "Beam_y_pixel", "monoE", "EnergyThres1", "ExposureTime",
    "Sample_Time", "SDD", "hexH", "hexV", "UserName", "GUPNumber",
    "ESAFNumber",
)
SAMPLE_KEYS_12IDB = (
    "name", "Io_flux", "It_flux", "sample_theta", "sample_x_sth",
    "sample_y_sav", "sample_y_stv", "sample_z_samx", "thickness",
    "temperature",
)
SAMPLE_KEYS_12IDC = (
    "name", "Io_flux", "It_flux", "sample_theta", "sample_x_sth",
    "sample_y_sav", "sample_y_stv", "thickness", "temperature",
)


def _metadata_keys(beamline: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if "12-ID-B" in beamline:
        return METADATA_KEYS_12IDB, SAMPLE_KEYS_12IDB
    if "12-ID-C" in beamline:
        return METADATA_KEYS_12IDC, SAMPLE_KEYS_12IDC
    return (), ()


def read_metadata(handle: Any, beamline: str) -> dict[str, Any]:
    """Read the APS 12-ID metadata blocks, skipping anything absent.

    Returns a flat dict.  Scalars are unwrapped from their 1-element arrays so
    that callers get plain Python numbers/strings.
    """
    meta_keys, sample_keys = _metadata_keys(beamline)
    result: dict[str, Any] = {}

    for key in meta_keys:
        value = _read_scalar(handle, f"/entry/Metadata/{key}")
        if value is not None:
            result[key] = value
    for key in sample_keys:
        value = _read_scalar(handle, f"/entry/sample/{key}")
        if value is not None:
            result[key] = value
    return result


def _read_scalar(handle: Any, path: str) -> Any:
    try:
        raw = handle[path][()]
    except (KeyError, TypeError, ValueError):
        return None
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    if isinstance(raw, np.ndarray):
        if raw.size == 0:
            return None
        if raw.size == 1:
            item = raw.reshape(-1)[0]
            return item.decode("utf-8", errors="replace") if isinstance(item, bytes) else item
        return raw
    return raw


def sniff(path: str) -> BeamlineLayout:
    """Open ``path`` just long enough to work out its beamline layout."""
    h5py = _require_h5py()
    with h5py.File(path, "r") as handle:
        return detect_layout(H5pyProbe(handle))


def read_image(
    path: str,
    entry: str,
    *,
    beamline: str = "unknown",
) -> tuple[np.ndarray, dict[str, Any]]:
    """Read an image or image stack plus metadata from an HDF5 file.

    Returns ``(data, metadata)`` where ``data`` is 2-D for a single frame or
    ``(n_frames, rows, cols)`` for a stack.

    Axis-order note
    ---------------
    MATLAB's ``h5read`` returns HDF5 arrays with their dimensions reversed, so
    ``openccdfile.m`` undoes that with ``R'`` (2-D) or ``permute(R,[2,1,3])``
    (3-D).  h5py already returns the arrays in on-disk order, which is the
    same orientation MATLAB arrives at after those transposes -- so **no
    transpose is applied here**.  Do not "fix" this by adding one.
    """
    h5py = _require_h5py()
    with h5py.File(path, "r") as handle:
        if entry not in handle:
            raise KeyError(
                f"HDF5 dataset {entry!r} not found in {path!r}. "
                "The beamline layout may have been mis-detected."
            )
        data = np.asarray(handle[entry][()], dtype=np.float64)
        metadata = read_metadata(handle, beamline)

    # Some writers store a single frame as a length-1 stack; collapse it so
    # downstream code does not have to special-case the difference.
    if data.ndim == 3 and data.shape[0] == 1:
        data = data[0]
    return data, metadata


__all__ = [
    "H5pyProbe",
    "lix_entry",
    "read_image",
    "read_metadata",
    "sniff",
]
