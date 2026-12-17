"""The viewer tab: file browser + image canvas + display controls.

Phase 1 of the port (see PROGRESS.md).  This is the Python counterpart of
``SAXSimageviewer.m``, minus the analysis tools that belong in the later
calibration and conversion tabs.

The panel owns no state of its own beyond widget positions: everything that
the other tabs need (the loaded image, the frame index, the mask) lives in
the shared :class:`~pysaxsproc.model.session.Session`.
"""

from __future__ import annotations

import os
import traceback
from contextlib import contextmanager

from ..calibration.tilt import q_lookup_for
from .info import info_html
from ..io import apply_setup_to_geometry, load_image, read_mask, read_setup_mat
from ..model import (
    EVENT_FRAME_CHANGED,
    EVENT_GEOMETRY_CHANGED,
    EVENT_IMAGE_LOADED,
    EVENT_MASK_CHANGED,
)
from ..model.session import Session
from .browser import FileBrowser
from .canvas import ImageCanvas
from .qaxes import QAxes, is_preset_geometry
from .qtcompat import QtCore, QtWidgets
from .typed_spin import TypedSpinBox
from .scaling import COLORMAPS, DEFAULT_LIMITS, DEFAULT_SCALING, SCALINGS


class _VerticalScrollArea(QtWidgets.QScrollArea):
    """Scrolls vertically only, and is never narrower than its contents.

    The side panel grew taller than a laptop screen with Setup Geometry.  A
    plain scroll area would let the splitter squeeze it and cut off the right
    of every row; asking the contents each time keeps it correct whatever the
    font.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def minimumSizeHint(self) -> QtCore.QSize:
        hint = super().minimumSizeHint()
        widget = self.widget()
        if widget is not None:
            bar = self.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent)
            hint.setWidth(widget.minimumSizeHint().width() + bar + 2 * self.frameWidth())
        return hint


class ViewerPanel(QtWidgets.QWidget):
    """Browse a folder and display 2-D detector images."""

    #: Emitted with a human-readable message for the main window's status bar.
    status_message = QtCore.pyqtSignal(str)
    #: "Frame index = 34/202" (or "" with no image), for the status bar.
    frame_text = QtCore.pyqtSignal(str)

    #: Play: time per frame (ms) when stepping through a stack automatically.
    PLAY_INTERVAL_MS = 250

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        # A counter, not a boolean: programmatic widget updates nest (the
        # image-loaded handler touches both the limit spins and the frame
        # slider), and a boolean would be cleared by the inner block.
        self._suppress_depth = 0
        # False until the X/Y range fields hold something meaningful (an
        # image has been shown, or the user typed a range).  Guards against
        # applying matplotlib's empty 0..1 axes as a "locked" region.
        self._zoom_range_set = False

        self.browser = FileBrowser()
        self.browser.file_selected.connect(self.open_path)
        self.browser.list_updated.connect(self.status_message)

        self.canvas = ImageCanvas()
        self.canvas.cursor_moved.connect(self.status_message)

        controls = _VerticalScrollArea()
        controls.setWidget(self._build_controls())

        # Connected only after the controls exist: _on_view_changed writes
        # into the X/Y range spin boxes, and constructing the canvas above can
        # already emit view_changed.
        self.canvas.view_changed.connect(self._on_view_changed)

        # The image, with the frame bar above it (browse the frames of a stack).
        centre = QtWidgets.QWidget()
        centre_layout = QtWidgets.QVBoxLayout(centre)
        centre_layout.setContentsMargins(0, 0, 0, 0)
        centre_layout.setSpacing(2)
        centre_layout.addWidget(self._build_frame_bar())
        centre_layout.addWidget(self.canvas, 1)
        self._play_timer = QtCore.QTimer(self)
        self._play_timer.setInterval(self.PLAY_INTERVAL_MS)
        self._play_timer.timeout.connect(self._on_play_tick)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.addWidget(self.browser)
        splitter.addWidget(centre)
        splitter.addWidget(controls)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([220, 760, 240])

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        session.subscribe(self._on_session_event)
        self._update_frame_controls()

    # -- construction ------------------------------------------------------

    def _build_frame_bar(self) -> QtWidgets.QWidget:
        """⏮ ‹ [frame] / N › ⏭ ▶ -- browse the 2-D frames of a stack (e.g. an
        HDF5 file with 202 images), as SAXSimageviewer's arrow buttons do."""
        bar = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(bar)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(2)
        style = self.style()
        icons = QtWidgets.QStyle.StandardPixmap

        def tool(icon, tooltip, handler):
            button = QtWidgets.QToolButton()
            button.setIcon(style.standardIcon(icon))
            button.setToolTip(tooltip)
            button.setAutoRaise(True)
            button.clicked.connect(handler)
            layout.addWidget(button)
            return button

        layout.addWidget(QtWidgets.QLabel("Frame"))
        self.first_frame_button = tool(icons.SP_MediaSkipBackward, "First frame", lambda: self.go_to_frame(0))
        self.previous_frame_button = tool(icons.SP_ArrowLeft, "Previous frame (Page Up)",
                                          lambda: self.step_frame(-1))
        self._frame_spin = TypedSpinBox()
        self._frame_spin.setRange(1, 1)
        self._frame_spin.setKeyboardTracking(False)
        self._frame_spin.setFixedWidth(64)
        self._frame_spin.setToolTip("Type a frame number and press Enter")
        self._frame_spin.valueChanged.connect(self._on_frame_spin)
        layout.addWidget(self._frame_spin)
        self._frame_count_label = QtWidgets.QLabel("/ 1")
        layout.addWidget(self._frame_count_label)
        self.next_frame_button = tool(icons.SP_ArrowRight, "Next frame (Page Down)", lambda: self.step_frame(1))
        self.last_frame_button = tool(icons.SP_MediaSkipForward, "Last frame", lambda: self.go_to_frame(-1))
        self.play_button = tool(icons.SP_MediaPlay, "Play: step through the frames (click again to pause)",
                                self.toggle_play)
        layout.addStretch(1)
        return bar

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        # Display group ----------------------------------------------------
        display_group = QtWidgets.QGroupBox("Display")
        form = QtWidgets.QFormLayout(display_group)

        self._scaling_box = QtWidgets.QComboBox()
        self._scaling_box.addItems(SCALINGS)
        # setCurrentText before connecting, so this does not fire the handler
        # during construction; the canvas is already built with the same
        # default, so the two agree without a signal.
        self._scaling_box.setCurrentText(DEFAULT_SCALING)
        self._scaling_box.currentTextChanged.connect(self._on_scaling_changed)
        form.addRow("Scale", self._scaling_box)

        self._colormap_box = QtWidgets.QComboBox()
        self._colormap_box.addItems(COLORMAPS)
        self._colormap_box.currentTextChanged.connect(self.canvas.set_colormap)
        form.addRow("Colormap", self._colormap_box)

        self._low_spin = self._make_limit_spin(DEFAULT_LIMITS[0])
        self._high_spin = self._make_limit_spin(DEFAULT_LIMITS[1])
        form.addRow("Min", self._low_spin)
        form.addRow("Max", self._high_spin)

        # Auto / Manual, as in SAXSimageviewer's "Color Scale" radio pair.
        # Manual by default: fixed limits make a scan series comparable frame
        # to frame, which is the usual reason for stepping through one.
        self._colour_auto = QtWidgets.QRadioButton("Auto")
        self._colour_auto.setToolTip("Recompute Min/Max from each image as it loads")
        colour_manual = QtWidgets.QRadioButton("Manual")
        colour_manual.setToolTip("Keep the Min/Max above across images")
        colour_manual.setChecked(True)
        # The group must be kept alive by the panel; a local would be garbage
        # collected and the buttons would stop being mutually exclusive.
        self._colour_mode = QtWidgets.QButtonGroup(self)
        self._colour_mode.addButton(self._colour_auto)
        self._colour_mode.addButton(colour_manual)
        self._colour_auto.toggled.connect(self._on_colour_auto_toggled)
        form.addRow(self._row(self._colour_auto, colour_manual))

        autoscale_button = QtWidgets.QPushButton("Auto scale now")
        autoscale_button.setToolTip("Fit Min/Max to the current image, once")
        autoscale_button.clicked.connect(self._on_autoscale)
        form.addRow(autoscale_button)

        layout.addWidget(display_group)

        # Image zoom group -------------------------------------------------
        # SAXSimageviewer's "Image Zoom" box.  The fields track pan/zoom
        # live, so the way to lock a region is: zoom to it, then click
        # Manual -- after which every image opens on that same region, which
        # is the whole point when comparing frames.
        zoom_group = QtWidgets.QGroupBox("Image zoom")
        zoom_form = QtWidgets.QFormLayout(zoom_group)

        self._zoom_auto = QtWidgets.QRadioButton("Auto")
        self._zoom_auto.setToolTip("Show the full detector each time an image loads")
        self._zoom_auto.setChecked(True)
        zoom_manual = QtWidgets.QRadioButton("Manual")
        zoom_manual.setToolTip("Open every image on the range below")
        self._zoom_mode = QtWidgets.QButtonGroup(self)
        self._zoom_mode.addButton(self._zoom_auto)
        self._zoom_mode.addButton(zoom_manual)
        self._zoom_auto.toggled.connect(self._on_zoom_auto_toggled)
        zoom_form.addRow(self._row(self._zoom_auto, zoom_manual))

        self._x_min_spin = self._make_range_spin()
        self._x_max_spin = self._make_range_spin()
        self._y_min_spin = self._make_range_spin()
        self._y_max_spin = self._make_range_spin()
        self._range_spins = (
            self._x_min_spin,
            self._x_max_spin,
            self._y_min_spin,
            self._y_max_spin,
        )
        for spin in self._range_spins:
            spin.setEnabled(False)  # auto mode owns the view at startup
        zoom_form.addRow("X", self._row(self._x_min_spin, self._x_max_spin))
        zoom_form.addRow("Y", self._row(self._y_min_spin, self._y_max_spin))

        full_button = QtWidgets.QPushButton("Full range")
        full_button.clicked.connect(self._on_full_range)
        zoom_form.addRow(full_button)

        layout.addWidget(zoom_group)

        # Frame group ------------------------------------------------------
        self._frame_group = QtWidgets.QGroupBox("Stack frame")
        frame_layout = QtWidgets.QVBoxLayout(self._frame_group)

        self._frame_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._frame_slider.setMinimum(0)
        self._frame_slider.valueChanged.connect(self._on_frame_slider)

        self._frame_label = QtWidgets.QLabel("frame 1 / 1")
        self._frame_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        frame_layout.addWidget(self._frame_slider)
        frame_layout.addWidget(self._frame_label)
        layout.addWidget(self._frame_group)

        # Correction group -------------------------------------------------
        correction_group = QtWidgets.QGroupBox("Corrections")
        correction_form = QtWidgets.QFormLayout(correction_group)

        self._offset_spin = QtWidgets.QDoubleSpinBox()
        self._offset_spin.setRange(-1e6, 1e6)
        self._offset_spin.setDecimals(3)
        self._offset_spin.valueChanged.connect(self._on_offset_changed)
        correction_form.addRow("Offset", self._offset_spin)

        mask_button = QtWidgets.QPushButton("Load mask…")
        mask_button.clicked.connect(self._on_load_mask)
        correction_form.addRow(mask_button)

        clear_mask_button = QtWidgets.QPushButton("Clear mask")
        clear_mask_button.clicked.connect(self._on_clear_mask)
        correction_form.addRow(clear_mask_button)

        layout.addWidget(correction_group)
        layout.addWidget(self._build_setup_group())

        # Info -------------------------------------------------------------
        info_group = QtWidgets.QGroupBox("Image")
        info_layout = QtWidgets.QVBoxLayout(info_group)
        self._info_label = QtWidgets.QLabel("No image loaded")
        # No word wrap: with it, Qt sizes a rich-text label for one line and
        # the info table below the file name is clipped away.
        self._info_label.setWordWrap(False)
        self._info_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop
                                      | QtCore.Qt.AlignmentFlag.AlignLeft)
        self._info_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        info_layout.addWidget(self._info_label)
        layout.addWidget(info_group)

        layout.addStretch(1)
        return panel

    #: (geometry attribute, label, decimals, minimum, maximum) for the Setup
    #: Geometry fields.  Beam centre is 1-based pixels, as in the setup file.
    SETUP_FIELDS = (
        ("beam_x", "BeamX (px)", 2, -1e5, 1e5),
        ("beam_y", "BeamY (px)", 2, -1e5, 1e5),
        ("sdd_mm", "SDD (mm)", 2, 0.0, 1e5),
        ("yaw_deg", "Yaw (°)", 3, -90.0, 90.0),
        ("incident_angle_deg", "Alpha_i (°)", 3, -90.0, 90.0),
        ("energy_kev", "Energy (keV)", 4, 0.0, 1000.0),
        ("pixel_size_mm", "Pixel size (mm)", 4, 0.0, 10.0),
    )

    def _build_setup_group(self) -> QtWidgets.QGroupBox:
        """Setup Geometry: load a setup file, view / edit the geometry, q axes.

        SAXSimageviewer's Plugin > Experiment Setup.  The values are the
        session's geometry, shared with the Calibration and 2D -> 1D tabs, so
        an edit here takes effect there too (and theirs show up here).
        """
        group = QtWidgets.QGroupBox("Setup Geometry")
        form = QtWidgets.QFormLayout(group)

        load_button = QtWidgets.QPushButton("Load setup file…")
        load_button.setToolTip("Read beam centre, SDD, yaw, alpha_i, energy and pixel size "
                               "from a MATLAB setup .mat (qCalibration or Experiment Setup)")
        load_button.clicked.connect(self._on_load_setup)
        form.addRow(load_button)

        self._setup_spins: dict[str, QtWidgets.QDoubleSpinBox] = {}
        for attribute, label, decimals, low, high in self.SETUP_FIELDS:
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setDecimals(decimals)
            # Applied on Enter / leaving the field / arrow keys, not on every
            # keystroke of a number being typed.
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(lambda value, a=attribute: self._on_setup_edited(a, value))
            self._setup_spins[attribute] = spin
            form.addRow(label, spin)

        self.setup_edit_check = QtWidgets.QCheckBox("Edit values")
        self.setup_edit_check.setToolTip("Unlock the values above; a change takes effect "
                                         "when you press Enter or leave the field")
        self.setup_edit_check.toggled.connect(self._set_setup_editable)
        self.show_q_check = QtWidgets.QCheckBox("Show qy, qz axes")
        self.show_q_check.setToolTip("q_y on the bottom axis and q_z on the left, pixel numbers "
                                     "on the top and right; untick for pixel numbers only")
        self.show_q_check.setChecked(True)
        self.show_q_check.toggled.connect(lambda _on: self._update_q_axes())
        form.addRow(self._row(self.setup_edit_check, self.show_q_check))

        self._set_setup_editable(False)
        self._sync_setup_fields()
        return group

    def _set_setup_editable(self, editable: bool) -> None:
        for spin in self._setup_spins.values():
            spin.setReadOnly(not editable)
            spin.setButtonSymbols(
                QtWidgets.QAbstractSpinBox.ButtonSymbols.UpDownArrows if editable
                else QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons
            )

    def _sync_setup_fields(self) -> None:
        geometry = self._session.geometry
        with self._suppressed():
            for attribute, spin in self._setup_spins.items():
                spin.setValue(float(getattr(geometry, attribute)))

    def _on_setup_edited(self, attribute: str, value: float) -> None:
        if self._suppress_depth:
            return
        setattr(self._session.geometry, attribute, float(value))
        self._session.notify(EVENT_GEOMETRY_CHANGED)

    def _on_load_setup(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load setup file", self._session.start_directory(),
            "MATLAB setup files (*.mat);;All files (*)"
        )
        if path:
            self.load_setup_file(path)

    def load_setup_file(self, path: str) -> bool:
        """Read a setup .mat into the session geometry; False on failure."""
        try:
            variable, fields = read_setup_mat(path)
            geometry = self._session.geometry
            # A file without ai is a transmission setup: alpha_i 0, not
            # whatever the previous file had.
            geometry.incident_angle_deg = 0.0
            applied = apply_setup_to_geometry(fields, geometry)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(
                self, "Could not read setup file",
                f"{os.path.basename(path)}\n\n{exc}\n\n{traceback.format_exc()}",
            )
            return False
        self._session.notify(EVENT_GEOMETRY_CHANGED)
        missing = [label for attribute, label, *_ in self.SETUP_FIELDS
                   if attribute not in applied and attribute != "incident_angle_deg"]
        message = f"Loaded setup '{variable}' from {os.path.basename(path)}"
        if missing:
            message += f" (not in file: {', '.join(missing)})"
        self.status_message.emit(message)
        return True

    def _update_q_axes(self) -> None:
        geometry = self._session.geometry
        q_axes = None
        if self.show_q_check.isChecked() and not is_preset_geometry(geometry):
            q_axes = QAxes.from_geometry(geometry)
        self.canvas.set_q_axes(q_axes)

    @staticmethod
    def _row(*widgets) -> QtWidgets.QWidget:
        """Put widgets side by side in one form row."""
        container = QtWidgets.QWidget()
        box = QtWidgets.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for widget in widgets:
            box.addWidget(widget)
        return container

    def _make_range_spin(self) -> QtWidgets.QDoubleSpinBox:
        """A zoom-range field, in 1-based pixel coordinates.

        1-based to match the status-bar readout, so a range read off the
        image can be typed straight in.  :meth:`_range_values` converts to
        the canvas's 0-based data coordinates.
        """
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(-1e6, 1e6)
        spin.setDecimals(1)
        spin.setSingleStep(10.0)
        # Without this the box emits on every keystroke, so typing "1024"
        # redraws at x=1, then 10, then 102 -- a visible flicker, and "1"
        # may be rejected as an inverted range mid-type.
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(self._on_range_changed)
        return spin

    def _make_limit_spin(self, value: float) -> QtWidgets.QDoubleSpinBox:
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(-1e12, 1e12)
        spin.setDecimals(4)
        # Set before connecting: the canvas already holds the same default, so
        # firing the handler here would be a no-op at best.
        spin.setValue(value)
        spin.valueChanged.connect(self._on_limits_changed)
        return spin

    # -- actions -----------------------------------------------------------

    def open_path(self, path: str) -> None:
        """Load ``path`` into the session, reporting failures in the UI.

        Re-opening the already-displayed file is a no-op.  Without this guard
        the browser's own selection update at the end of this method bounces
        back through ``file_selected`` and loads the file a second time --
        expensive for a large HDF5 stack, and visible as a zoom reset.
        """
        current = self._session.image
        if current is not None and current.path == path:
            return

        try:
            image = load_image(
                path,
                operation=self._session.image_operation,
                group_chooser=self._choose_lix_group,
            )
        except InterruptedError:
            return
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(
                self,
                "Could not open image",
                f"{os.path.basename(path)}\n\n{exc}\n\n{traceback.format_exc()}",
            )
            return

        self._session.set_image(image)
        self.browser.select_path(path)

    def open_file_dialog(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Open detector image",
            self._session.start_directory(),
            "Images (*.tif *.tiff *.h5 *.hdf5 *.hdf *.nxs *.png *.bmp *.img);;"
            "All files (*)",
        )
        if path:
            self.open_path(path)

    def step_file(self, delta: int) -> None:
        self.browser.step(delta)

    def _choose_lix_group(self, groups: tuple[str, ...]):
        """Ask which measurement group / detector to read from a LiX file."""
        group, accepted = QtWidgets.QInputDialog.getItem(
            self, "NSLS-II LiX file", "Measurement group:", list(groups), 0, False
        )
        if not accepted:
            return None
        detector, accepted = QtWidgets.QInputDialog.getItem(
            self, "NSLS-II LiX file", "Detector:", ["SAXS", "WAXS"], 0, False
        )
        if not accepted:
            return None
        return group, detector

    def _on_load_mask(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Load good-pixel mask",
            self._session.start_directory(),
            "Mask images (*.bmp *.tif *.tiff *.png);;All files (*)",
        )
        if not path:
            return
        try:
            mask = read_mask(path)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Could not load mask", str(exc))
            return

        # Session.current_frame() silently ignores a mismatched mask, so
        # without this check the status bar would claim success while nothing
        # was actually masked.
        image = self._session.image
        if image is not None and mask.shape != image.frame_shape:
            QtWidgets.QMessageBox.warning(
                self,
                "Mask does not fit",
                f"The mask is {mask.shape[1]} × {mask.shape[0]} px but the "
                f"image is {image.frame_shape[1]} × {image.frame_shape[0]} px. "
                "It will not be applied.",
            )
            return

        self._session.mask = mask
        self._session.notify(EVENT_MASK_CHANGED)
        self.status_message.emit(f"Mask loaded: {os.path.basename(path)}")

    def _on_clear_mask(self) -> None:
        self._session.mask = None
        self._session.notify(EVENT_MASK_CHANGED)

    def _on_autoscale(self) -> None:
        low, high = self.canvas.autoscale()
        self._set_limit_spins(low, high)

    # -- control callbacks -------------------------------------------------

    def _on_colour_auto_toggled(self, checked: bool) -> None:
        # Greyed rather than hidden: the numbers stay readable, and the user
        # can see what autoscaling chose.
        self._low_spin.setEnabled(not checked)
        self._high_spin.setEnabled(not checked)
        if checked:
            self._on_autoscale()

    def _on_zoom_auto_toggled(self, checked: bool) -> None:
        for spin in self._range_spins:
            spin.setEnabled(not checked)
        if checked:
            self.canvas.reset_view()
            return
        # Switching to Manual deliberately does nothing to the view: the
        # fields already hold whatever is on screen (they track pan and
        # zoom), so "zoom to a feature, then click Manual" locks that region.
        # With no image loaded there is nothing meaningful in them yet -- the
        # axes are matplotlib's empty 0..1 -- so the range is marked unset
        # and the first image gets the full view instead of a one-pixel
        # corner.
        self._zoom_range_set = self._session.image is not None

    def _on_full_range(self) -> None:
        """Show the whole detector, and record it in the range fields."""
        self.canvas.reset_view()

    def _range_values(self) -> tuple[float, float, float, float]:
        """The range fields as 0-based data coordinates for the canvas."""
        return (
            self._x_min_spin.value() - 1.0,
            self._x_max_spin.value() - 1.0,
            self._y_min_spin.value() - 1.0,
            self._y_max_spin.value() - 1.0,
        )

    def _on_range_changed(self, _value: float) -> None:
        if self._suppress_depth or self._zoom_auto.isChecked():
            return
        self._zoom_range_set = True
        self.canvas.set_view(*self._range_values())

    def _on_view_changed(
        self, x_min: float, x_max: float, y_min: float, y_max: float
    ) -> None:
        """Mirror the canvas's visible region into the range fields.

        Runs in both modes: in Auto the fields are a read-out of the current
        zoom, which is what makes switching to Manual useful.

        Suppressed during a reload.  Drawing a new image resets the axes to
        full extent, which would overwrite the manual range here -- and
        ``_apply_zoom_policy`` reads it back out a moment later, so the
        locked region would silently become "whole image" on the first load.
        """
        if self._suppress_depth:
            return
        with self._suppressed():
            self._x_min_spin.setValue(x_min + 1.0)
            self._x_max_spin.setValue(x_max + 1.0)
            self._y_min_spin.setValue(y_min + 1.0)
            self._y_max_spin.setValue(y_max + 1.0)

    def _apply_zoom_policy(self) -> None:
        """Set the view for a newly loaded image, per the Auto/Manual choice."""
        if self._zoom_auto.isChecked() or not self._zoom_range_set:
            self.canvas.reset_view()
            self._zoom_range_set = True
        else:
            self.canvas.set_view(*self._range_values())

    def _on_scaling_changed(self, scaling: str) -> None:
        # Only rescale in auto mode.  In manual mode the typed limits are the
        # whole point, and silently replacing them on a lin/log switch would
        # lose values the user chose deliberately.  (Switching to linear while
        # holding log limits does look dark -- "Auto scale now" is one click.)
        self.canvas.set_scaling(scaling, rescale=self._colour_auto.isChecked())
        self._set_limit_spins(*self.canvas.limits)

    def _on_limits_changed(self, _value: float) -> None:
        if self._suppress_depth:
            return
        self.canvas.set_limits(self._low_spin.value(), self._high_spin.value())

    def _on_frame_slider(self, value: int) -> None:
        if self._suppress_depth:
            return
        self._session.set_frame(value)

    def _on_frame_spin(self, value: int) -> None:
        if self._suppress_depth:
            return
        self._session.set_frame(value - 1)

    # -- frame browsing ------------------------------------------------------

    def n_frames(self) -> int:
        image = self._session.image
        return image.n_frames if image else 1

    def go_to_frame(self, index: int) -> None:
        """Show frame ``index`` (0-based; -1 = the last)."""
        if self._session.image is None:
            return
        self._session.set_frame(index if index >= 0 else self.n_frames() + index)

    def step_frame(self, delta: int) -> None:
        """Previous (-1) / next (+1) frame of the stack; stays at the ends."""
        if self._session.image is None:
            return
        self._session.set_frame(self._session.frame_index + delta)

    def toggle_play(self) -> None:
        if self._play_timer.isActive():
            self.stop_play()
        elif self.n_frames() > 1:
            if self._session.frame_index >= self.n_frames() - 1:
                self.go_to_frame(0)            # from the end: start again
            self._play_timer.start()
            self.play_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_MediaPause))

    def stop_play(self) -> None:
        self._play_timer.stop()
        self.play_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_MediaPlay))

    def _on_play_tick(self) -> None:
        if self._session.image is None or self._session.frame_index >= self.n_frames() - 1:
            self.stop_play()
            return
        self.step_frame(1)

    def _on_offset_changed(self, value: float) -> None:
        if self._suppress_depth:
            return
        self._session.geometry.offset = value
        self._session.notify(EVENT_GEOMETRY_CHANGED)

    # -- session events ----------------------------------------------------

    def _on_session_event(self, event: str) -> None:
        if event == EVENT_IMAGE_LOADED:
            self.stop_play()
            # The offset was typed for the previous file; keeping it would
            # silently subtract it from this one.
            self._session.geometry.offset = 0.0
            with self._suppressed():
                self._offset_spin.setValue(0.0)

            # keep_limits is the inverse of "auto": with auto off the colour
            # range the user set survives the new file, which is what makes a
            # scan series comparable frame to frame.
            # keep_view=False here, then _apply_zoom_policy sets the view:
            # in Manual mode the recorded range is reapplied rather than the
            # previous image's incidental one.  Suppressed so that the axes
            # reset inside the redraw does not overwrite that range.
            with self._suppressed():
                self._redraw(
                    keep_view=False, keep_limits=not self._colour_auto.isChecked()
                )
            self._set_limit_spins(*self.canvas.limits)
            self._apply_zoom_policy()
            self._mark_beam()
            self._update_frame_controls()
            self._update_title()
            self._update_info()
        elif event == EVENT_FRAME_CHANGED:
            self._redraw(keep_view=True)
            self._update_frame_controls()
            self._update_title()
        elif event == EVENT_MASK_CHANGED:
            self._redraw(keep_view=True)
        elif event == EVENT_GEOMETRY_CHANGED:
            self._redraw(keep_view=True)
            self._mark_beam()
            self._update_info()
            self._sync_setup_fields()

    def _mark_beam(self) -> None:
        """Keep the q readout in step with the geometry.

        The Viewer no longer draws a beam-centre cross (user request,
        2026-12-03): the beam centre is listed in the Image panel instead, and
        the Calibration tab still marks it where it matters, while lining up
        rings.
        """
        geometry = self._session.geometry
        self.canvas.set_q_lookup(q_lookup_for(geometry))
        self._update_q_axes()

    def _redraw(self, *, keep_view: bool, keep_limits: bool | None = None) -> None:
        self.canvas.set_image(
            self._session.current_frame(),
            keep_view=keep_view,
            keep_limits=keep_limits,
        )

    @contextmanager
    def _suppressed(self):
        """Update widgets programmatically without re-triggering handlers."""
        self._suppress_depth += 1
        try:
            yield
        finally:
            self._suppress_depth -= 1

    def _set_limit_spins(self, low: float, high: float) -> None:
        with self._suppressed():
            self._low_spin.setValue(low)
            self._high_spin.setValue(high)

    def _update_frame_controls(self) -> None:
        image = self._session.image
        frames = image.n_frames if image else 1
        self._frame_group.setVisible(frames > 1)

        with self._suppressed():
            self._frame_slider.setMaximum(max(0, frames - 1))
            self._frame_slider.setValue(self._session.frame_index)

        self._frame_label.setText(f"frame {self._session.frame_index + 1} / {frames}")

        # The frame bar above the image: always there, active for a stack.
        with self._suppressed():
            self._frame_spin.setRange(1, max(1, frames))
            self._frame_spin.setValue(self._session.frame_index + 1)
        self._frame_count_label.setText(f"/ {frames}")
        at_start = self._session.frame_index <= 0
        at_end = self._session.frame_index >= frames - 1
        for button, enabled in ((self.first_frame_button, not at_start), (self.previous_frame_button, not at_start),
                                (self.next_frame_button, not at_end), (self.last_frame_button, not at_end),
                                (self.play_button, frames > 1)):
            button.setEnabled(enabled and frames > 1)
        self._frame_spin.setEnabled(frames > 1)
        self.frame_text.emit(f"Frame index = {self._session.frame_index + 1}/{frames}" if image else "")

    def _update_title(self) -> None:
        """Caption the image with its file name (and frame, for a stack)."""
        image = self._session.image
        if image is None:
            self.canvas.set_title("")
            return
        title = image.name
        if image.n_frames > 1:
            title += f"  [{self._session.frame_index + 1}/{image.n_frames}]"
        self.canvas.set_title(title)

    def _update_info(self) -> None:
        image = self._session.image
        if image is None:
            self._info_label.setText("No image loaded")
            return
        self._info_label.setText(info_html(image, self._session.geometry))
