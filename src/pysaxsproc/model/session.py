"""The single shared application state.

This replaces the MATLAB base-workspace variables (``SAXSimageviewerhandle``,
``qCalData``) and the ``getgihandle``/``setgihandle`` pair that the three
MATLAB apps used to stay in sync.  One :class:`Session` instance is created by
the main window and handed to every panel.

Deliberately framework-free: no Qt imports here, so the state and its
notification logic can be unit-tested headlessly.  The Qt layer subscribes via
:meth:`Session.subscribe` and re-emits as signals if it wants to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .geometry import ImageOperation, ScatteringGeometry
from .settings import ConversionSettings


@dataclass
class LoadedImage:
    """One image as it came off disk, before any session-level processing.

    ``data`` is always stored in *display orientation*: row 0 is the bottom of
    the image as drawn.  See :mod:`pysaxsproc.io.loader` for why, and for the
    MATLAB ``flipud`` convention this matches.

    For a multi-frame HDF5 stack ``data`` is 3-D with shape
    ``(n_frames, rows, cols)``.
    """

    data: np.ndarray
    path: str = ""
    name: str = ""
    directory: str = ""
    beamline: str = "unknown"
    h5_entry: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def is_stack(self) -> bool:
        return self.data.ndim == 3

    @property
    def n_frames(self) -> int:
        return self.data.shape[0] if self.is_stack else 1

    @property
    def frame_shape(self) -> tuple[int, int]:
        return self.data.shape[-2:]

    def frame(self, index: int = 0) -> np.ndarray:
        """Return a single 2-D frame."""
        if not self.is_stack:
            return self.data
        return self.data[index]


# Event names passed to subscribers.  Kept as plain strings rather than an enum
# so that panels can subscribe to names they care about without importing an
# enum; the set is small and documented here.
EVENT_IMAGE_LOADED = "image_loaded"      # a new file was opened
EVENT_FRAME_CHANGED = "frame_changed"    # stack frame index changed
EVENT_GEOMETRY_CHANGED = "geometry_changed"  # beam centre / SDD / energy etc.
EVENT_MASK_CHANGED = "mask_changed"
EVENT_CONVERSION_CHANGED = "conversion_changed"  # q bins, sector, corrections


class Session:
    """Mutable application state shared by all panels."""

    def __init__(self) -> None:
        self.geometry = ScatteringGeometry()
        self.conversion = ConversionSettings()
        self.image_operation = ImageOperation()
        self.image: LoadedImage | None = None
        self.frame_index: int = 0
        #: The folder chosen with File > Set Home Folder; every load/save dialog
        #: starts here.  Remembered between runs by the main window.
        self.home_directory: str = ""
        self.mask: np.ndarray | None = None
        self._subscribers: list[Callable[[str], None]] = []

    # -- notification ------------------------------------------------------

    def subscribe(self, callback: Callable[[str], None]) -> None:
        """Register ``callback(event_name)`` to be called on state changes."""
        self._subscribers.append(callback)

    def notify(self, event: str) -> None:
        for callback in list(self._subscribers):
            callback(event)

    def start_directory(self) -> str:
        """Where file dialogs open: the home folder, else the image's folder,
        else the user's home -- never the folder Python was started from."""
        import os

        if self.home_directory and os.path.isdir(self.home_directory):
            return self.home_directory
        if self.image is not None and self.image.directory and os.path.isdir(self.image.directory):
            return self.image.directory
        return os.path.expanduser("~")

    # -- image -------------------------------------------------------------

    def set_image(self, image: LoadedImage, *, identify_detector: bool = True) -> None:
        """Install a newly loaded image and refresh dependent geometry.

        When ``identify_detector`` is set and the image size matches a known
        detector, the matching preset is applied -- this mirrors detQCalib's
        ``loadImageFile``, which silently reconfigures itself from the image
        dimensions.

        The preset is applied only when the detector *changes*.  detQCalib
        re-applied it on demand (its "Check data in use" button), but here
        this runs on every file load, so re-applying it would reset a fitted
        beam centre and distance to the nominal values the moment the user
        stepped to the next frame of the same detector.
        """
        from .constants import identify_detector as _identify  # local: avoid cycle

        self.image = image
        self.frame_index = 0
        rows, columns = image.frame_shape
        self.geometry.rows = rows
        self.geometry.columns = columns
        if image.beamline and image.beamline != "unknown":
            self.geometry.beamline = image.beamline

        if identify_detector:
            name = _identify((rows, columns))
            if name != "Other" and name != self.geometry.detector:
                self.geometry.apply_detector_preset(name)
                # The preset's nominal row/col can disagree with the actual
                # image (binned or cropped readout); the image wins.
                self.geometry.rows = rows
                self.geometry.columns = columns

        self.notify(EVENT_IMAGE_LOADED)

    def set_frame(self, index: int) -> None:
        if self.image is None:
            return
        index = max(0, min(index, self.image.n_frames - 1))
        if index != self.frame_index:
            self.frame_index = index
            self.notify(EVENT_FRAME_CHANGED)

    def current_frame(self) -> np.ndarray | None:
        """The 2-D array currently being displayed, after offset and masking.

        Follows ``SAXSimageviewer.m`` ``loadImage``: subtract ``offset``, then
        multiply by the mask.  Orientation operations are *not* applied here --
        they are applied once at load time by the loader, as MATLAB does.
        """
        if self.image is None:
            return None
        frame = self.image.frame(self.frame_index)
        if self.geometry.offset:
            frame = frame - self.geometry.offset
        if self.mask is not None and self.mask.shape == frame.shape:
            frame = frame * self.mask
        return frame
