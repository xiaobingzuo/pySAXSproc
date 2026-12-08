"""Top-level image loading: format dispatch and orientation.

Orientation convention -- read this before changing anything here
----------------------------------------------------------------
MATLAB's ``SAXSimageviwerLoadimage.m`` ends with::

    handles.ImX = double(flipud(handles.ImX));
    saxs.image  = handles.ImX;

and the viewer axes are configured with ``set(handles.ImageAxes,'ydir','normal')``
(``SAXSimageviewer.m`` line ~3307).  So MATLAB stores a vertically flipped
copy of the file contents and then draws it bottom-up.

pySAXSproc does the same: :func:`load_image` returns ``flipud(raw)`` and the
viewer draws it with ``origin="lower"``.  Two things follow, and both matter:

* On screen the result is identical to MATLAB.
* Array indices are identical to MATLAB's ``saxs.image`` indices, so a beam
  centre stored in an existing ``.mat`` calibration file still points at the
  same pixel.  (MATLAB is 1-based, Python 0-based: MATLAB ``(x, y)`` is Python
  ``[y - 1, x - 1]``.)

Keeping the raw orientation instead and drawing with ``origin="upper"`` would
look the same but would silently flip the meaning of every stored beam centre.
"""

from __future__ import annotations

import os
from typing import Callable

import numpy as np

from ..model.geometry import ImageOperation
from ..model.session import LoadedImage
from . import hdf5, images

HDF5_EXTENSIONS = {".h5", ".hdf", ".hdf5", ".nxs"}

#: Callback used to resolve an NSLS-II LiX file's group/detector choice.
#: Signature: ``(candidate_groups) -> (group_name, detector)`` where detector
#: is "SAXS" or "WAXS".  Returning None aborts the load.
GroupChooser = Callable[[tuple[str, ...]], "tuple[str, str] | None"]


def load_image(
    path: str,
    *,
    operation: ImageOperation | None = None,
    group_chooser: GroupChooser | None = None,
    beamline: str | None = None,
    h5_entry: str | None = None,
) -> LoadedImage:
    """Load a detector image from ``path``.

    Parameters
    ----------
    operation:
        Orientation fixes to apply after reading (MATLAB ``imgoperation``).
    group_chooser:
        Only consulted for NSLS-II LiX HDF5 files, which contain several
        measurement groups.  If omitted, the first group and the SAXS detector
        are used.
    beamline, h5_entry:
        Override auto-detection.  Supply both when re-loading a file whose
        layout is already known -- it skips the sniffing step.
    """
    extension = os.path.splitext(path)[1].lower()

    if extension in HDF5_EXTENSIONS:
        data, detected_beamline, entry, metadata = _load_hdf5(
            path, group_chooser, beamline, h5_entry
        )
    else:
        data = images.read_image(path)
        detected_beamline = beamline or "unknown"
        entry = ""
        metadata = {}

    data = _to_display_orientation(data)

    if operation is not None:
        data = _apply_operation(data, operation)

    directory, filename = os.path.split(path)
    return LoadedImage(
        data=data,
        path=path,
        name=filename,
        directory=directory,
        beamline=detected_beamline,
        h5_entry=entry,
        metadata=metadata,
    )


def _load_hdf5(
    path: str,
    group_chooser: GroupChooser | None,
    beamline: str | None,
    h5_entry: str | None,
) -> tuple[np.ndarray, str, str, dict]:
    if beamline is not None and h5_entry is not None:
        data, metadata = hdf5.read_image(path, h5_entry, beamline=beamline)
        return data, beamline, h5_entry, metadata

    layout = hdf5.sniff(path)

    if layout.needs_group_choice:
        groups = layout.candidate_groups
        if not groups:
            raise ValueError(
                f"{path!r} looks like an NSLS-II LiX file but contains no "
                "top-level groups to read."
            )
        if group_chooser is not None:
            choice = group_chooser(groups)
            if choice is None:
                raise InterruptedError("Image load cancelled by user.")
            group, detector = choice
        else:
            group, detector = groups[0], "SAXS"
        resolved_beamline, entry = hdf5.lix_entry(group, detector)
    else:
        resolved_beamline, entry = layout.beamline, layout.entry

    data, metadata = hdf5.read_image(path, entry, beamline=resolved_beamline)
    return data, resolved_beamline, entry, metadata


def _to_display_orientation(data: np.ndarray) -> np.ndarray:
    """Apply MATLAB's ``flipud``, per the module docstring."""
    if isinstance(data, hdf5.LazyStack):
        return data.with_transform(np.flipud)       # each frame, when it is read
    if data.ndim == 2:
        return np.flipud(data)
    if data.ndim == 3:
        # Stack: flip each frame's rows, leaving frame order alone.
        return data[:, ::-1, :]
    raise ValueError(f"Expected a 2-D image or 3-D stack, got shape {data.shape}.")


def _apply_operation(data: np.ndarray, operation: ImageOperation) -> np.ndarray:
    if isinstance(data, hdf5.LazyStack):
        return data.with_transform(operation.apply)
    if data.ndim == 2:
        return operation.apply(data)
    return np.stack([operation.apply(frame) for frame in data])


#: Orderings offered by the file browser.  "name" is the default because a
#: numbered scan series (``sample_0001.tif`` ...) then appears in acquisition
#: order, which is how a measurement is stepped through.  "time" (newest
#: first, i.e. reversed) is the other common one: during a live experiment the
#: file you want is the one that just landed.
SORT_KEYS = ("name", "time", "size")


def list_image_files(
    directory: str, *, sort_by: str = "name", reverse: bool = False
) -> list[str]:
    """Filenames in ``directory`` this loader can read, sorted.

    ``sort_by`` is one of :data:`SORT_KEYS`.  Ties break on the lowercased
    name so the order is deterministic -- files written in the same second
    are common on a fast detector, and a wobbling list is unusable when you
    are arrow-keying through it.

    Lives here rather than in the viewer so it can be used (and tested)
    without Qt.
    """
    if sort_by not in SORT_KEYS:
        raise ValueError(f"sort_by must be one of {SORT_KEYS}, got {sort_by!r}")
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []

    records: list[tuple[str, float, int]] = []
    for entry in entries:
        # Every probe is guarded: a scan directory is often being written to
        # while it is listed, so files can vanish between scandir and stat.
        try:
            if not is_supported(entry.name) or not entry.is_file():
                continue
            info = entry.stat()
        except OSError:
            continue
        records.append((entry.name, info.st_mtime, info.st_size))

    if sort_by == "time":
        records.sort(key=lambda record: (record[1], record[0].lower()))
    elif sort_by == "size":
        records.sort(key=lambda record: (record[2], record[0].lower()))
    else:
        records.sort(key=lambda record: record[0].lower())
    if reverse:
        records.reverse()
    return [record[0] for record in records]


def list_subdirectories(directory: str) -> list[str]:
    """Immediate subfolder names of ``directory``, case-insensitively sorted.

    Used by the browser's folder panel.  A measurement folder typically holds
    one subfolder per detector (SAXS / WAXS / PE), and switching between them
    is a constant action, so they get their own list rather than being mixed
    in with the files.
    """
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    names = []
    for entry in entries:
        try:
            if entry.is_dir():
                names.append(entry.name)
        except OSError:
            continue
    return sorted(names, key=str.lower)


def is_supported(path: str) -> bool:
    """True if ``path`` has an extension this loader recognises."""
    extension = os.path.splitext(path)[1].lower()
    return (
        extension in HDF5_EXTENSIONS
        or extension in images.TIFF_EXTENSIONS
        or extension in images.GENERIC_EXTENSIONS
    )
