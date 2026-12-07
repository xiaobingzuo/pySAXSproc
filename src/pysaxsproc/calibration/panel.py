"""The Calibration tab -- the Python counterpart of ``detQCalib.mlapp``.

Workflow, as in detQCalib:

1. Load a calibrant image in the Image Viewer tab (it is shared through the
   session; the detector is identified from the image size).
2. Pick the calibrant standard, and adjust beam centre / SDD / yaw / energy
   until the predicted rings sit roughly on the real ones.  The rings redraw
   on every edit; "Pick beam centre" sets the centre from a click.
3. "Refine": search for peaks across each ring's band, then fit the beam
   centre, SDD and yaw within the ± ranges.  Refine again to re-search with
   the improved geometry -- with a poor start the second pass is the one
   that converges.

Differences from detQCalib worth knowing:

* The image is shown here, not pushed into the viewer window -- the rings
  are drawn on this tab's own canvas.  The fitted geometry still lands in
  the shared session, so the viewer marks the beam centre and reports q.
* There are no separate "auto update" / "manual update" ring modes: rings
  always follow the current values, using the full tilt model at every yaw.
  (detQCalib drew plain circles for yaw <= 5° while fitting with yaw.)
* Refine skips pixels of a mask loaded here ("Load mask…", e.g. a
  detector goodpix BMP), or else of the Mask tab's mask; skipped pixels are
  tinted on the image.  The colour range can be set by hand (Min / Max).

All maths lives in the Qt-free modules beside this one; this file is wiring.
"""

from __future__ import annotations

import os
import traceback
from contextlib import contextmanager

import numpy as np

from ..io import apply_setup_to_geometry, read_mask, read_setup_mat
from ..model import (
    CALIBRANT_ORDER,
    CALIBRANT_STANDARDS,
    DETECTORS,
    EVENT_FRAME_CHANGED,
    EVENT_GEOMETRY_CHANGED,
    EVENT_IMAGE_LOADED,
    EVENT_MASK_CHANGED,
)
from ..model.session import Session
from ..viewer.canvas import ImageCanvas
from ..viewer.typed_spin import TypedDoubleSpinBox
from ..viewer.qtcompat import QtCore, QtWidgets
from ..viewer.scaling import SCALINGS
from .fit import FitResult, fit_geometry
from .peaks import DEFAULT_MIN_R, RingPeaks, find_ring_peaks
from .tilt import TiltGeometry, q_lookup_for, ring_trace

#: detQCalib has nine Q rows.
N_RINGS = 9

#: Geometry column widths, in digit widths of the font.  Set at the user's
#: request (2026-12-03): the value column 25 % narrower than its earlier
#: stretched width (172 px -> 129 px in the default window) and the fit-range
#: column wider by the same amount (71 px -> 114 px).  25.8 digits still holds
#: "-99999.999"; both stay correct at any screen scaling.
VALUE_COLUMN_DIGITS = 25.8
RANGE_COLUMN_DIGITS = 22.8

#: Points per drawn ring (detQCalib also drew 360).
DISPLAY_POINTS = 360

# Magenta as in detQCalib, but heavier: on the jet colormap a thin magenta
# line vanishes against the red of the ring it is meant to mark.  The band
# edges are white so they read against the blue background.
RING_STYLE = dict(color="magenta", linestyle="-", linewidth=1.6, alpha=1.0)
BAND_STYLE = dict(color="white", linestyle="--", linewidth=0.8, alpha=0.75)
#: Pixels Refine will skip: translucent magenta, as in the Mask tab.
MASK_RGBA = (255, 0, 255, 110)
PEAK_STYLE = dict(color="white", marker="o", markersize=3, linestyle="none",
                  markeredgecolor="black", markeredgewidth=0.4)


class CalibrationPanel(QtWidgets.QWidget):
    """Fit detector geometry to a calibrant ring pattern."""

    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._suppress_depth = 0
        # True while this panel is the one announcing a geometry change, so
        # its own GEOMETRY_CHANGED handler does not re-read the spins it has
        # just written from.
        self._publishing = False
        # The image is drawn lazily: redrawing a 9-megapixel frame on a tab
        # nobody is looking at would slow down stepping through files.
        self._image_dirty = True
        self._shown_shape: tuple[int, int] | None = None
        self._last_detector: str | None = None
        self._peaks: list[RingPeaks] = []
        self._last_fit: FitResult | None = None
        # A mask loaded just for refining; None = use the session (Mask tab) mask.
        self._refine_mask: np.ndarray | None = None
        self._refine_mask_name = ""

        self.canvas = ImageCanvas()
        self.canvas.cursor_moved.connect(self.status_message)
        self.canvas.pixel_clicked.connect(self._on_pixel_clicked)

        controls = self._build_controls()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(controls.sizeHint().width() + 24)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.addWidget(self.canvas)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        session.subscribe(self._on_session_event)
        self._sync_from_session()
        self._apply_standard(self._standard_box.currentText())
        self._on_refine_mask_changed()

    # -- construction ------------------------------------------------------

    def _spin(
        self,
        low: float,
        high: float,
        decimals: int,
        step: float,
        handler,
        tooltip: str = "",
        typed: bool = False,
    ) -> QtWidgets.QDoubleSpinBox:
        # typed: no arrows, wheel or step keys -- the value changes only by
        # typing (see viewer.typed_spin).
        spin = TypedDoubleSpinBox() if typed else QtWidgets.QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        # Otherwise typing "1433" redraws the rings at 1, 14, 143.
        spin.setKeyboardTracking(False)
        if tooltip:
            spin.setToolTip(tooltip)
        spin.valueChanged.connect(handler)
        return spin

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        # Detector ---------------------------------------------------------
        detector_group = QtWidgets.QGroupBox("Detector")
        detector_form = QtWidgets.QFormLayout(detector_group)
        self._detector_box = QtWidgets.QComboBox()
        self._detector_box.addItems([*DETECTORS, "Other"])
        self._detector_box.setToolTip(
            "Set automatically from the image size. Choosing one loads its "
            "nominal beam centre, distance and fit ranges."
        )
        self._detector_box.activated.connect(self._on_detector_chosen)
        detector_form.addRow("Detector", self._detector_box)
        self._pixel_spin = self._spin(0.001, 10.0, 4, 0.001, self._on_geometry_edited)
        detector_form.addRow("Pixel (mm)", self._pixel_spin)
        self._size_label = QtWidgets.QLabel("no image")
        detector_form.addRow("Image", self._size_label)
        layout.addWidget(detector_group)

        # Geometry ---------------------------------------------------------
        geometry_group = QtWidgets.QGroupBox("Geometry")
        grid = QtWidgets.QGridLayout(geometry_group)
        grid.addWidget(QtWidgets.QLabel("<i>value</i>"), 0, 1)
        fit_range = QtWidgets.QLabel("<i>± fit range</i>")
        fit_range.setToolTip("How far Refine may move each value. 0 holds it fixed.")
        grid.addWidget(fit_range, 0, 2)

        edited = self._on_geometry_edited
        self._beam_x_spin = self._spin(-1e5, 1e5, 2, 0.5, edited, "1-based column")
        self._beam_y_spin = self._spin(-1e5, 1e5, 2, 0.5, edited, "1-based row, as displayed")
        self._sdd_spin = self._spin(1.0, 1e5, 3, 0.5, edited)
        self._yaw_spin = self._spin(-89.0, 89.0, 3, 0.1, edited,
                                    "Detector rotation about its horizontal axis")
        self._energy_spin = self._spin(1.0, 200.0, 4, 0.1, edited)
        self._d_beam_x_spin = self._spin(0.0, 1e4, 1, 5.0, self._noop)
        self._d_beam_y_spin = self._spin(0.0, 1e4, 1, 5.0, self._noop)
        self._d_sdd_spin = self._spin(0.0, 1e5, 1, 5.0, self._noop)
        self._d_yaw_spin = self._spin(0.0, 45.0, 2, 0.5, self._noop)

        rows = (
            ("Beam X (px)", self._beam_x_spin, self._d_beam_x_spin),
            ("Beam Y (px)", self._beam_y_spin, self._d_beam_y_spin),
            ("SDD (mm)", self._sdd_spin, self._d_sdd_spin),
            ("Yaw (°)", self._yaw_spin, self._d_yaw_spin),
            ("Energy (keV)", self._energy_spin, None),
        )
        for index, (label, value_spin, range_spin) in enumerate(rows, start=1):
            grid.addWidget(QtWidgets.QLabel(label), index, 0)
            # Values need room for 5 integer digits and 2-3 decimals; the fit
            # ranges are 3-4 digits.  Sized from the font, so it holds at any
            # screen scaling.
            value_spin.setFixedWidth(self._digits_width(value_spin, VALUE_COLUMN_DIGITS))
            grid.addWidget(value_spin, index, 1)
            if range_spin is not None:
                range_spin.setFixedWidth(self._digits_width(range_spin, RANGE_COLUMN_DIGITS))
                grid.addWidget(range_spin, index, 2)
        # Fixed value/range widths; any spare width goes to the labels.
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 0)

        self._pick_button = QtWidgets.QPushButton("Pick beam centre")
        self._pick_button.setCheckable(True)
        self._pick_button.setToolTip("Then click the image at the beam centre")
        load_button = QtWidgets.QPushButton("Load .mat setup…")
        load_button.setToolTip(
            "Read beam centre, SDD, yaw and energy from a MATLAB setup file "
            "(saxs / waxs / laxs, or qCalData)"
        )
        load_button.clicked.connect(self._on_load_setup)
        grid.addWidget(self._pick_button, len(rows) + 1, 0, 1, 2)
        grid.addWidget(load_button, len(rows) + 2, 0, 1, 3)
        layout.addWidget(geometry_group)

        # Calibrant --------------------------------------------------------
        calibrant_group = QtWidgets.QGroupBox("Calibrant rings (q, Å⁻¹)")
        calibrant_outer = QtWidgets.QVBoxLayout(calibrant_group)
        self._standard_box = QtWidgets.QComboBox()
        self._standard_box.addItems(CALIBRANT_ORDER)
        self._standard_box.setCurrentText("Agbeh_SAXS")
        self._standard_box.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._standard_box.activated.connect(
            lambda _index: self._apply_standard(self._standard_box.currentText())
        )
        # On its own row, not in the ring grid: in the grid, the "Standard"
        # label set the width of the Q1..Q5 column and squeezed the q values.
        standard_row = QtWidgets.QHBoxLayout()
        standard_row.addWidget(QtWidgets.QLabel("Standard"))
        standard_row.addWidget(self._standard_box)
        standard_row.addStretch(1)
        calibrant_outer.addLayout(standard_row)

        calibrant_layout = QtWidgets.QGridLayout()
        calibrant_outer.addLayout(calibrant_layout)
        self._ring_checks: list[QtWidgets.QCheckBox] = []
        self._ring_spins: list[QtWidgets.QDoubleSpinBox] = []
        for index in range(N_RINGS):
            check = QtWidgets.QCheckBox(f"Q{index + 1}")
            check.toggled.connect(self._on_rings_edited)
            spin = self._spin(0.0, 50.0, 5, 0.001, self._on_rings_edited, typed=True)
            spin.setMinimumWidth(self._text_width(spin, "99.99999"))
            self._ring_checks.append(check)
            self._ring_spins.append(spin)
            # Two columns of rows keep the panel short enough to avoid
            # scrolling on a laptop screen.
            row, column = index % 5, 2 * (index // 5)
            calibrant_layout.addWidget(check, row, column)
            calibrant_layout.addWidget(spin, row, column + 1)
        for column in (1, 3):
            calibrant_layout.setColumnStretch(column, 1)
        layout.addWidget(calibrant_group)

        # Refine -----------------------------------------------------------
        refine_group = QtWidgets.QGroupBox("Refine")
        refine_form = QtWidgets.QFormLayout(refine_group)
        self._band_spin = QtWidgets.QSpinBox()
        self._band_spin.setRange(4, 500)
        self._band_spin.setKeyboardTracking(False)
        self._band_spin.setToolTip(
            "Width in pixels of the strip searched across each ring (dashed lines)"
        )
        self._band_spin.valueChanged.connect(self._on_rings_edited)
        refine_form.addRow("Band (px)", self._band_spin)
        self._min_r_spin = self._spin(0.0, 1.0, 2, 0.05, self._noop,
                                      "Minimum correlation of a slice's Gaussian fit")
        self._min_r_spin.setValue(DEFAULT_MIN_R)
        refine_form.addRow("Min fit r", self._min_r_spin)
        self._use_mask_check = QtWidgets.QCheckBox("Skip masked pixels")
        self._use_mask_check.setToolTip(
            "Ignore slices that cross a bad pixel (masked pixels are tinted on the image)"
        )
        self._use_mask_check.setChecked(True)
        self._use_mask_check.toggled.connect(lambda _on: self._on_refine_mask_changed())
        refine_form.addRow(self._use_mask_check)
        self._mask_label = QtWidgets.QLabel()
        self._mask_label.setWordWrap(True)
        refine_form.addRow(self._mask_label)
        load_mask_button = QtWidgets.QPushButton("Load mask…")
        load_mask_button.setToolTip(
            "A mask used only for refining (e.g. the detector's goodpix BMP). "
            "Without one, the Mask tab's mask is used.")
        load_mask_button.clicked.connect(self._on_load_refine_mask)
        self._clear_mask_button = QtWidgets.QPushButton("Use Mask tab's")
        self._clear_mask_button.setToolTip("Forget the loaded mask; use the Mask tab's mask")
        self._clear_mask_button.clicked.connect(self._on_clear_refine_mask)
        refine_form.addRow(self._row(load_mask_button, self._clear_mask_button))

        refine_button = QtWidgets.QPushButton("Refine")
        refine_button.setToolTip("Find ring peaks, then fit beam centre, SDD and yaw")
        refine_button.clicked.connect(self.refine)
        clear_button = QtWidgets.QPushButton("Clear peaks")
        clear_button.clicked.connect(self._on_clear_peaks)
        refine_form.addRow(self._row(refine_button, clear_button))
        layout.addWidget(refine_group)

        # Display ----------------------------------------------------------
        display_group = QtWidgets.QGroupBox("Display")
        display_form = QtWidgets.QFormLayout(display_group)
        self._scaling_box = QtWidgets.QComboBox()
        self._scaling_box.addItems(SCALINGS)
        self._scaling_box.setCurrentText(self.canvas.scaling)
        self._scaling_box.currentTextChanged.connect(self._on_scaling_changed)
        display_form.addRow("Scale", self._scaling_box)
        # Colour range in the units of the chosen scale (log10 counts for
        # "log"), like the Viewer's Min/Max.  Narrowing it brings out weak
        # rings that the automatic percentile range leaves dark.
        self._low_spin = QtWidgets.QDoubleSpinBox()
        self._high_spin = QtWidgets.QDoubleSpinBox()
        for spin in (self._low_spin, self._high_spin):
            spin.setRange(-1e12, 1e12)
            spin.setDecimals(3)
            spin.setSingleStep(0.1)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._on_limits_edited)
        display_form.addRow("Min / Max", self._row(self._low_spin, self._high_spin))
        autoscale_button = QtWidgets.QPushButton("Auto scale")
        autoscale_button.setToolTip("Fit Min/Max to the image (1st–99.5th percentile)")
        autoscale_button.clicked.connect(self._on_autoscale)
        display_form.addRow(autoscale_button)
        layout.addWidget(display_group)

        # Result -----------------------------------------------------------
        result_group = QtWidgets.QGroupBox("Result")
        result_layout = QtWidgets.QVBoxLayout(result_group)
        self._result_label = QtWidgets.QLabel("Not refined yet.")
        self._result_label.setWordWrap(True)
        self._result_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        result_layout.addWidget(self._result_label)
        layout.addWidget(result_group)

        layout.addStretch(1)
        return panel

    @staticmethod
    def _digits_width(widget: QtWidgets.QWidget, digits: float) -> int:
        """``digits`` digit-widths of the widget's font, so sizes follow DPI and font."""
        return round(digits * widget.fontMetrics().horizontalAdvance("0"))

    @staticmethod
    def _text_width(spin: QtWidgets.QAbstractSpinBox, sample: str) -> int:
        """Width that shows ``sample`` in ``spin``, plus its arrows and frame."""
        text = spin.fontMetrics().horizontalAdvance(sample)
        arrows = spin.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent)
        return text + arrows + 16

    @staticmethod
    def _row(*widgets) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        box = QtWidgets.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for widget in widgets:
            box.addWidget(widget)
        return container

    def _noop(self, *_args) -> None:
        """Handler for spins that are only read when Refine runs."""

    # -- display range -----------------------------------------------------

    def _sync_limit_spins(self) -> None:
        low, high = self.canvas.limits
        with self._suppressed():
            self._low_spin.setValue(low)
            self._high_spin.setValue(high)

    def _on_limits_edited(self, _value=None) -> None:
        if self._suppress_depth:
            return
        self.canvas.set_limits(self._low_spin.value(), self._high_spin.value())

    def _on_autoscale(self) -> None:
        self.canvas.autoscale()
        self._sync_limit_spins()

    def _on_scaling_changed(self, scaling: str) -> None:
        # The old limits are in the old scale's units, so always rescale.
        self.canvas.set_scaling(scaling, rescale=True)
        self._sync_limit_spins()

    # -- refine mask -------------------------------------------------------

    def refine_mask(self) -> tuple[np.ndarray | None, str]:
        """The mask Refine will use, and a description of where it came from."""
        image = self._session.image
        shape = tuple(image.frame_shape) if image is not None else None
        if self._refine_mask is not None:
            if shape is not None and self._refine_mask.shape != shape:
                return None, (f"<b>Loaded mask {self._refine_mask_name} does not fit "
                              f"this image</b> — not used")
            return self._refine_mask, f"loaded mask {self._refine_mask_name}"
        mask = self._session.mask
        if mask is not None and (shape is None or mask.shape == shape):
            return mask, "the Mask tab's mask"
        return None, "none"

    def _on_refine_mask_changed(self) -> None:
        mask, source = self.refine_mask()
        if mask is not None:
            bad = int(np.count_nonzero(mask <= 0))
            text = f"Mask: {source} ({bad:,} masked pixels)"
        else:
            text = f"Mask: {source}"
        if not self._use_mask_check.isChecked():
            text += " — <i>off</i>"
        self._mask_label.setText(text)
        self._clear_mask_button.setEnabled(self._refine_mask is not None)
        self._draw_mask()

    def _on_load_refine_mask(self) -> None:
        start = self._session.start_directory()
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Mask for refining", start,
            "Mask images (*.bmp *.tif *.tiff *.png);;All files (*)")
        if path:
            self.load_refine_mask(path)

    def load_refine_mask(self, path: str) -> bool:
        try:
            mask = read_mask(path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(self, "Could not read mask", str(exc))
            return False
        image = self._session.image
        if image is not None and mask.shape != tuple(image.frame_shape):
            QtWidgets.QMessageBox.warning(
                self, "Mask does not fit",
                f"The mask is {mask.shape[1]} × {mask.shape[0]} px but the image is "
                f"{image.frame_shape[1]} × {image.frame_shape[0]} px.")
            return False
        self._refine_mask = mask
        self._refine_mask_name = os.path.basename(path)
        self._use_mask_check.setChecked(True)
        self._on_refine_mask_changed()
        self.status_message.emit(f"Refine mask loaded: {self._refine_mask_name}")
        return True

    def _on_clear_refine_mask(self) -> None:
        self._refine_mask = None
        self._refine_mask_name = ""
        self._on_refine_mask_changed()

    def _draw_mask(self) -> None:
        """Tint the pixels Refine will skip, so a misfit mask is obvious."""
        mask, _ = self.refine_mask()
        if (not self._use_mask_check.isChecked() or mask is None
                or self._shown_shape != mask.shape or not (mask <= 0).any()):
            self.canvas.set_image_overlay("mask", None)
            return
        rgba = np.zeros((*mask.shape, 4), dtype=np.uint8)
        rgba[mask <= 0] = MASK_RGBA
        self.canvas.set_image_overlay("mask", rgba)

    # -- session <-> widgets -----------------------------------------------

    @contextmanager
    def _suppressed(self):
        self._suppress_depth += 1
        try:
            yield
        finally:
            self._suppress_depth -= 1

    def _sync_from_session(self) -> None:
        """Copy the session geometry into the widgets."""
        geometry = self._session.geometry
        with self._suppressed():
            self._beam_x_spin.setValue(geometry.beam_x)
            self._beam_y_spin.setValue(geometry.beam_y)
            self._sdd_spin.setValue(geometry.sdd_mm)
            self._yaw_spin.setValue(geometry.yaw_deg)
            self._energy_spin.setValue(geometry.energy_kev)
            self._pixel_spin.setValue(geometry.pixel_size_mm)
            self._detector_box.setCurrentText(
                geometry.detector if geometry.detector in DETECTORS else "Other"
            )
        image = self._session.image
        if image is not None:
            rows, columns = image.frame_shape
            self._size_label.setText(f"{columns} × {rows} px")
        else:
            self._size_label.setText("no image")

        # A detector switch (new image size, or chosen by hand) also brings
        # that detector's band width, fit ranges and usual calibrant, as
        # detQCalib's updateDetectorSetting does.
        if geometry.detector != self._last_detector:
            self._last_detector = geometry.detector
            self._apply_detector_extras(geometry.detector)

    def _apply_detector_extras(self, name: str) -> None:
        preset = DETECTORS.get(name)
        if preset is None:
            return
        with self._suppressed():
            self._band_spin.setValue(int(preset.band_width))
            self._d_beam_x_spin.setValue(preset.d_beam_x)
            self._d_beam_y_spin.setValue(preset.d_beam_y)
            self._d_sdd_spin.setValue(preset.d_sdd)
            self._d_yaw_spin.setValue(preset.d_yaw)
            self._standard_box.setCurrentText(preset.default_standard)
        self._apply_standard(preset.default_standard)

    def _publish_geometry(self) -> None:
        """Write the geometry widgets into the session and tell everyone."""
        geometry = self._session.geometry
        geometry.beam_x = self._beam_x_spin.value()
        geometry.beam_y = self._beam_y_spin.value()
        geometry.sdd_mm = self._sdd_spin.value()
        geometry.yaw_deg = self._yaw_spin.value()
        geometry.energy_kev = self._energy_spin.value()
        geometry.pixel_size_mm = self._pixel_spin.value()
        self._publishing = True
        try:
            self._session.notify(EVENT_GEOMETRY_CHANGED)
        finally:
            self._publishing = False

    def _tilt(self) -> TiltGeometry:
        return TiltGeometry.from_values(
            self._beam_x_spin.value(),
            self._beam_y_spin.value(),
            self._sdd_spin.value(),
            self._yaw_spin.value(),
            self._energy_spin.value(),
            self._pixel_spin.value(),
        )

    def _active_q(self) -> list[float]:
        return [
            spin.value()
            for check, spin in zip(self._ring_checks, self._ring_spins)
            if check.isChecked() and spin.value() > 0
        ]

    def _apply_standard(self, name: str) -> None:
        """Fill the Q rows from a calibrant standard ("None" leaves them)."""
        standard = CALIBRANT_STANDARDS.get(name)
        if standard is None or not standard.q_values:
            return
        self._set_rings(standard.q_values, standard.enabled)

    def _set_rings(self, q_values, enabled) -> None:
        with self._suppressed():
            for index in range(N_RINGS):
                if index < len(q_values):
                    self._ring_spins[index].setValue(q_values[index])
                    self._ring_checks[index].setChecked(bool(enabled[index]))
                else:
                    self._ring_spins[index].setValue(0.0)
                    self._ring_checks[index].setChecked(False)
        self._draw_rings()

    # -- widget callbacks --------------------------------------------------

    def _on_geometry_edited(self, _value=None) -> None:
        if self._suppress_depth:
            return
        self._publish_geometry()
        self._draw_rings()

    def _on_rings_edited(self, _value=None) -> None:
        if self._suppress_depth:
            return
        self._draw_rings()

    def _on_detector_chosen(self, _index: int) -> None:
        name = self._detector_box.currentText()
        geometry = self._session.geometry
        geometry.apply_detector_preset(name)
        image = self._session.image
        if image is not None:
            # The image's real size wins over the preset's nominal one.
            geometry.rows, geometry.columns = image.frame_shape
        self._last_detector = None  # force the extras for a hand-picked detector
        self._sync_from_session()
        self._publish_geometry()
        self._draw_rings()

    def _on_pixel_clicked(self, x: float, y: float) -> None:
        if not self._pick_button.isChecked():
            return
        self._pick_button.setChecked(False)
        with self._suppressed():
            # Canvas coordinates are 0-based; geometry is 1-based.
            self._beam_x_spin.setValue(x + 1.0)
            self._beam_y_spin.setValue(y + 1.0)
        self._publish_geometry()
        self._draw_rings()
        self.status_message.emit(f"Beam centre set to ({x + 1.0:.1f}, {y + 1.0:.1f})")

    def _on_load_setup(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load MATLAB setup file", self._session.start_directory(),
            "MATLAB files (*.mat);;All files (*)"
        )
        if not path:
            return
        try:
            variable, fields = read_setup_mat(path)
            applied = apply_setup_to_geometry(fields, self._session.geometry)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(
                self, "Could not read setup file",
                f"{os.path.basename(path)}\n\n{exc}\n\n{traceback.format_exc()}",
            )
            return

        geometry = self._session.geometry
        self._sync_from_session()
        if "calibrant_q_values" in applied and geometry.calibrant_q_values:
            # Only the rings that were ticked are saved, so all are ticked.
            q_values = geometry.calibrant_q_values[:N_RINGS]
            if geometry.calibrant_name in CALIBRANT_STANDARDS:
                with self._suppressed():
                    self._standard_box.setCurrentText(geometry.calibrant_name)
            self._set_rings(q_values, [True] * len(q_values))
        self._publish_geometry()
        self._draw_rings()
        missing = [name for name in ("beam_x", "sdd_mm", "yaw_deg", "energy_kev")
                   if name not in applied]
        message = f"Loaded {variable} from {os.path.basename(path)}"
        if missing:
            message += f" (not in file: {', '.join(missing)})"
        self.status_message.emit(message)

    def _on_clear_peaks(self) -> None:
        self._peaks = []
        self.canvas.set_overlay("peaks", [])

    # -- refine ------------------------------------------------------------

    def refine(self) -> None:
        """Find ring peaks around the predicted rings, then fit the geometry."""
        frame = self._session.current_frame()
        if frame is None:
            self.status_message.emit("Load a calibrant image in the Viewer first.")
            return
        q_values = self._active_q()
        if not q_values:
            self.status_message.emit("Tick at least one calibrant ring.")
            return

        mask = self.refine_mask()[0] if self._use_mask_check.isChecked() else None
        if mask is not None and mask.shape != frame.shape:
            mask = None
        initial = self._tilt()
        pixel = self._pixel_spin.value()
        half_widths = {
            "beam_x": self._d_beam_x_spin.value(),
            "beam_y": self._d_beam_y_spin.value(),
            "sdd_px": self._d_sdd_spin.value() / pixel,
            "yaw_deg": self._d_yaw_spin.value(),
        }

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            peaks = find_ring_peaks(
                frame, initial, q_values, self._band_spin.value(),
                self._min_r_spin.value(), mask,
            )
            result = fit_geometry(peaks, initial, half_widths)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(
                self, "Refine failed", f"{exc}\n\n{traceback.format_exc()}"
            )
            return
        QtWidgets.QApplication.restoreOverrideCursor()

        self._peaks = peaks
        self._last_fit = result
        if result.n_points == 0:
            self._draw_peaks()
            self._result_label.setText(
                "<b>No peaks found.</b> Line the rings up more closely by hand, "
                "widen the band, or lower <i>Min fit r</i>, then refine again."
            )
            return

        fitted = result.geometry
        with self._suppressed():
            self._beam_x_spin.setValue(fitted.beam_x)
            self._beam_y_spin.setValue(fitted.beam_y)
            self._sdd_spin.setValue(fitted.sdd_px * pixel)
            self._yaw_spin.setValue(fitted.yaw_deg)

        geometry = self._session.geometry
        geometry.calibrant_name = self._standard_box.currentText()
        geometry.calibrant_q_values = tuple(q_values)
        image = self._session.image
        if image is not None:
            geometry.calibrant_image_file = image.name
            geometry.calibrant_image_path = image.directory
        self._publish_geometry()
        self._draw_rings()
        self._draw_peaks()
        self._result_label.setText(self._describe(result, len(q_values), pixel))
        self.status_message.emit(
            f"Refined on {result.n_points} peaks: rms Δq = {result.rms_q:.2e} Å⁻¹"
        )

    @staticmethod
    def _describe(result: FitResult, n_requested: int, pixel: float) -> str:
        before, after = result.initial, result.geometry
        rows = [
            ("Beam X", f"{before.beam_x:.2f}", f"{after.beam_x:.2f}", "beam_x"),
            ("Beam Y", f"{before.beam_y:.2f}", f"{after.beam_y:.2f}", "beam_y"),
            ("SDD mm", f"{before.sdd_px * pixel:.3f}", f"{after.sdd_px * pixel:.3f}", "sdd_px"),
            ("Yaw °", f"{before.yaw_deg:.3f}", f"{after.yaw_deg:.3f}", "yaw_deg"),
        ]
        table = ["<table cellspacing='4'><tr><th></th><th>before</th><th>after</th></tr>"]
        for label, old, new, name in rows:
            note = "" if name in result.free else " <i>(fixed)</i>"
            if name in result.at_bound:
                note = " <b style='color:#c60'>at limit</b>"
            table.append(f"<tr><td>{label}</td><td>{old}</td><td>{new}{note}</td></tr>")
        table.append("</table>")

        rings = ["<table cellspacing='4'><tr><th>q</th><th>peaks</th><th>mean Δq</th></tr>"]
        for ring in result.rings:
            rings.append(
                f"<tr><td>{ring.q:.5f}</td><td>{ring.count}</td>"
                f"<td>{ring.mean:+.1e}</td></tr>"
            )
        rings.append("</table>")

        lines = [
            f"<b>{result.n_points}</b> peaks on <b>{len(result.rings)}</b> of "
            f"{n_requested} rings; rms Δq = <b>{result.rms_q:.2e}</b> Å⁻¹",
            "".join(table),
        ]
        if result.at_bound:
            lines.append(
                "<b style='color:#c60'>A parameter stopped at its ± limit.</b> "
                "Widen that range and refine again."
            )
        lines.append("".join(rings))
        lines.append("<i>Refine again to re-search with the new geometry.</i>")
        return "<br>".join(lines)

    # -- drawing -----------------------------------------------------------

    def _refresh_image(self) -> None:
        frame = self._session.current_frame()
        new_shape = None if frame is None else frame.shape
        same_image = new_shape is not None and new_shape == self._shown_shape
        # Colour limits are kept across images, as in the Viewer: the page
        # opens on log 0-5 (DEFAULT_LIMITS) and keeps whatever Min/Max the
        # user sets; Auto scale is a one-off fit.  Only the view resets.
        self.canvas.set_image(frame, keep_view=same_image, keep_limits=True)
        if frame is not None and not same_image:
            self.canvas.reset_view()
        self._shown_shape = new_shape
        self._image_dirty = False
        image = self._session.image
        title = image.name if image is not None else ""
        if image is not None and image.n_frames > 1:
            title += f"  [{self._session.frame_index + 1}/{image.n_frames}]"
        self.canvas.set_title(title)
        # A new image gets automatic limits; show them in Min/Max.
        self._sync_limit_spins()
        # A new shape clears the axes, overlays included.
        self._draw_rings()
        self._draw_peaks()
        self._on_refine_mask_changed()

    def _draw_rings(self) -> None:
        geometry = self._session.geometry
        self.canvas.set_q_lookup(q_lookup_for(geometry))
        if self._pixel_spin.value() <= 0 or self._energy_spin.value() <= 0:
            self.canvas.set_overlay("rings", [])
            return
        tilt = self._tilt()
        band = self._band_spin.value()
        lines = []
        for q in self._active_q():
            trace = ring_trace(q, tilt, DISPLAY_POINTS, band)
            for points, style in (
                (trace.centre, RING_STYLE),
                (trace.inner, BAND_STYLE),
                (trace.outer, BAND_STYLE),
            ):
                # Close the loop, then shift to the canvas's 0-based frame.
                closed = np.vstack([points, points[:1]]) - 1.0
                lines.append(dict(x=closed[:, 0], y=closed[:, 1], **style))
        self.canvas.set_overlay("rings", lines)
        beam_x, beam_y = self._beam_x_spin.value(), self._beam_y_spin.value()
        self.canvas.mark_beam_centre(beam_x - 1.0, beam_y - 1.0)

    def _draw_peaks(self) -> None:
        if not self._peaks:
            self.canvas.set_overlay("peaks", [])
            return
        points = np.vstack([ring.points for ring in self._peaks]) - 1.0
        self.canvas.set_overlay("peaks", [dict(x=points[:, 0], y=points[:, 1], **PEAK_STYLE)])

    # -- session events ----------------------------------------------------

    def _on_session_event(self, event: str) -> None:
        if event == EVENT_IMAGE_LOADED:
            # Peaks belong to the image they were found on.
            self._peaks = []
            self._sync_from_session()
            self._image_dirty = True
        elif event in (EVENT_FRAME_CHANGED, EVENT_MASK_CHANGED):
            self._image_dirty = True
            self._on_refine_mask_changed()
        elif event == EVENT_GEOMETRY_CHANGED:
            if not self._publishing:
                self._sync_from_session()
                self._draw_rings()
            return
        else:
            return
        if self.isVisible():
            self._refresh_image()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._image_dirty:
            self._refresh_image()
