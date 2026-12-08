"""HDF5 reading, including APS 12-ID metadata extraction.

``h5py`` is imported lazily so that the rest of the package (and its tests)
work in environments where h5py is not installed.

Multi-frame stacks are not read into memory: :func:`read_image` returns a
:class:`LazyStack` that reads a frame from the file when it is asked for
(and keeps the last few).  A 202-frame Eiger file (1679 x 1475) would
otherwise take 4 GB as float64 and seconds to open, every time one steps to
the next file.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Callable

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


class LazyStack:
    """The frames of a 3-D HDF5 dataset, read one at a time on demand.

    Looks enough like a ``(n_frames, rows, cols)`` float64 array for
    :class:`~pysaxsproc.model.session.LoadedImage`: ``ndim``, ``shape``,
    ``dtype``, ``len()``, ``stack[i]`` (one frame), and ``np.asarray(stack)``
    (everything -- only when really needed).  ``transforms`` are applied to
    each frame after reading (display orientation, image operation).

    The file is opened for each read (a few ms), not kept open: an open
    handle would lock the file on Windows.
    """

    ndim = 3
    dtype = np.dtype(np.float64)

    def __init__(self, path: str, entry: str, shape: tuple[int, int, int],
                 transforms: tuple[Callable[[np.ndarray], np.ndarray], ...] = (),
                 cache_size: int = 4) -> None:
        self.path = path
        self.entry = entry
        self._raw_shape = tuple(int(n) for n in shape)
        self.transforms = tuple(transforms)
        self.cache_size = cache_size
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._shape: tuple[int, int, int] | None = None

    def with_transform(self, transform: Callable[[np.ndarray], np.ndarray]) -> "LazyStack":
        """A new stack whose frames also go through ``transform``."""
        return LazyStack(self.path, self.entry, self._raw_shape, self.transforms + (transform,),
                         self.cache_size)

    @property
    def shape(self) -> tuple[int, int, int]:
        if self._shape is None:
            if not self.transforms:
                self._shape = self._raw_shape
            else:                       # a transform may swap the axes (transpose)
                self._shape = (self._raw_shape[0],) + self[0].shape
        return self._shape

    def __len__(self) -> int:
        return self._raw_shape[0]

    def _read(self, index: int) -> np.ndarray:
        h5py = _require_h5py()
        with h5py.File(self.path, "r") as handle:
            frame = np.asarray(handle[self.entry][index], dtype=np.float64)
        for transform in self.transforms:
            frame = transform(frame)
        return np.ascontiguousarray(frame)

    def frame(self, index: int) -> np.ndarray:
        n = len(self)
        if index < 0:
            index += n
        if not 0 <= index < n:
            raise IndexError(f"frame {index} out of range (0..{n - 1})")
        if index in self._cache:
            self._cache.move_to_end(index)
            return self._cache[index]
        frame = self._read(index)
        self._cache[index] = frame
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return frame

    def __getitem__(self, key):
        if isinstance(key, (int, np.integer)):
            return self.frame(int(key))
        return np.asarray(self)[key]     # anything fancier: the whole stack

    def __array__(self, dtype=None, copy=None):
        data = np.stack([self.frame(i) for i in range(len(self))])
        return data if dtype is None else data.astype(dtype)

    def __getstate__(self):
        state = dict(self.__dict__)
        state["_cache"] = OrderedDict()   # do not ship cached frames to other processes
        return state


def read_image(
    path: str,
    entry: str,
    *,
    beamline: str = "unknown",
) -> tuple[np.ndarray, dict[str, Any]]:
    """Read an image or image stack plus metadata from an HDF5 file.

    Returns ``(data, metadata)`` where ``data`` is 2-D for a single frame or
    ``(n_frames, rows, cols)`` for a stack -- a :class:`LazyStack` that reads
    frames on demand, so opening a big stack is instant.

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
        dataset = handle[entry]
        if dataset.ndim == 3 and dataset.shape[0] > 1:
            data = LazyStack(path, entry, dataset.shape)
        else:
            data = np.asarray(dataset[()], dtype=np.float64)
        metadata = read_metadata(handle, beamline)

    # Some writers store a single frame as a length-1 stack; collapse it so
    # downstream code does not have to special-case the difference.
    if isinstance(data, np.ndarray) and data.ndim == 3 and data.shape[0] == 1:
        data = data[0]
    return data, metadata


__all__ = [
    "H5pyProbe",
    "LazyStack",
    "lix_entry",
    "read_image",
    "read_metadata",
    "sniff",
]
