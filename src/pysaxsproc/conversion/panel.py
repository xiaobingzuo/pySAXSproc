"""The 2D → 1D tab -- the Python counterpart of ``qCalibration.mlapp``.

Inputs come from the shared session: the geometry from the Calibration tab
(or a loaded setup file), the mask from the Mask tab.  This tab adds the q
bins, the sector, intensity corrections and normalisation, and runs the
conversion -- on the image shown in the Viewer, or on a batch of files.

What is converted is drawn on the image: pixels that will *not* be used
(masked, outside the sector) are greyed, and the sector edges are drawn.
The 1-D result is plotted below the image.

Setup files (``.mat``) are read and written in qCalibration's format; see
:mod:`pysaxsproc.conversion.setupfile`.
"""

from __future__ import annotations

import os
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np

from ..calibration.tilt import TiltGeometry
from ..model import (
    ABS_INT_STANDARDS,
    EVENT_CONVERSION_CHANGED,
    EVENT_FRAME_CHANGED,
    EVENT_GEOMETRY_CHANGED,
    EVENT_IMAGE_LOADED,
    EVENT_MASK_CHANGED,
)
from ..model.session import Session
from ..viewer.canvas import ImageCanvas
from ..viewer.typed_spin import TypedDoubleSpinBox, TypedSpinBox
from ..viewer.scaling import SCALINGS
from ..viewer.qtcompat import Figure, FigureCanvasQTAgg, NavigationToolbar2QT, QtCore, QtWidgets
from ..io import read_mask
from . import masks
from .integrate import ERROR_MODELS
from .absint import DEFAULT_Q_RANGES, Calibration, Curve, calibrate, read_curve
from .plan import ConversionPlan, build_plan, resolved_q_limits
from .qbins import Q_MODES, QArrayError
from .maps_view import panels_for_plan, panels_for_setup_fields
from .maps_window import MapsWindow
from .run import (
    ConversionResult,
    convert_file,
    convert_loaded,
    output_path_for,
    convert_in_worker,
    sort_by_time,
    start_workers,
    write_dat,
)
from ..io import read_setup_mat
from .setupfile import load_setup, save_setup

#: Profiles kept on the plot.
PLOT_HISTORY = 8

#: Parallel conversion: default worker count (measured best value ~8, never
#: more than the machine has), and the batch size per worker below which the
#: few seconds of worker start-up cost more than they save.
DEFAULT_WORKERS = max(2, min(8, (os.cpu_count() or 2) - 1))
PARALLEL_MIN_FILES_PER_WORKER = 3

UNUSED_RGBA = (40, 40, 40, 150)
SECTOR_STYLE = dict(color="cyan", linewidth=1.2, linestyle="--")

#: Labels of the five parameters of each segmented mode.
COMB_LABELS = {
    "CombLinear": ("dq1", "q2", "dq2", "q3", "dq3"),
    "CombLogLinear": ("q2", "log points", "dq2", "q3", "dq3"),
    "3Log": ("log points 1", "q2", "log points 2", "q3", "log points 3"),
}

#: Which of those five are point counts (shown as whole numbers).
COMB_COUNT_FIELDS = {"CombLinear": (), "CombLogLinear": (1,), "3Log": (0, 2, 4)}

#: Modes where Points is typed in; for the others it is the resulting count.
TYPED_POINT_MODES = ("Linear", "Log")


@dataclass
class _Batch:
    """Running totals of one Convert-files run."""

    total: int
    plot: bool
    done: int = 0
    converted: dict = field(default_factory=dict)   # file number -> results
    failures: list = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)


def _clock(seconds: float) -> str:
    """12.3 s, 4 min 05 s, 1 h 02 min."""
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, secs = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes} min {secs:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


class ProfilePlot(QtWidgets.QWidget):
    """Log-log I(q) plot of the most recent conversions."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._figure = Figure(figsize=(6, 3), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._axes = self._figure.add_subplot(111)
        self._lines: list = []
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(NavigationToolbar2QT(self._canvas, self))
        layout.addWidget(self._canvas)
        self._style_axes()

    def _style_axes(self) -> None:
        self._axes.set_xscale("log")
        self._axes.set_yscale("log")
        self._axes.set_xlabel("q (Å⁻¹)")
        self._axes.set_ylabel("I(q)")
        self._axes.grid(True, which="both", alpha=0.25)

    def add(self, result: ConversionResult) -> None:
        scaled = result.scaled
        good = scaled.intensity > 0
        if not good.any():
            return
        (line,) = self._axes.plot(scaled.q[good], scaled.intensity[good], label=result.label)
        self._lines.append(line)
        while len(self._lines) > PLOT_HISTORY:
            self._lines.pop(0).remove()
        self._axes.relim()
        self._axes.autoscale_view()
        self._axes.legend(fontsize=8, loc="best")
        self._canvas.draw_idle()

    def add_curve(self, q, intensity, label: str, **style) -> None:
        """A comparison curve (calibration fit, reference) kept in the history."""
        q, intensity = np.asarray(q), np.asarray(intensity)
        good = intensity > 0
        if not good.any():
            return
        (line,) = self._axes.plot(q[good], intensity[good], label=label, **style)
        self._lines.append(line)
        while len(self._lines) > PLOT_HISTORY:
            self._lines.pop(0).remove()
        self._axes.relim()
        self._axes.autoscale_view()
        self._axes.legend(fontsize=8, loc="best")
        self._canvas.draw_idle()

    def clear(self) -> None:
        self._axes.clear()
        self._lines.clear()
        self._style_axes()
        self._canvas.draw_idle()

    @property
    def line_count(self) -> int:
        return len(self._lines)


class ConversionPanel(QtWidgets.QWidget):
    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._suppress_depth = 0
        self._plan: ConversionPlan | None = None
        self._plan_error = ""
        self._image_dirty = True
        self._shown_shape: tuple[int, int] | None = None
        self.last_results: list[ConversionResult] = []
        self.maps_window: MapsWindow | None = None
        self._stop_requested = False
        self.batch_running = False

        self.canvas = ImageCanvas()
        self.canvas.cursor_moved.connect(self.status_message)
        self.plot = ProfilePlot()

        left = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        left.addWidget(self.canvas)
        left.addWidget(self.plot)
        left.setSizes([520, 320])

        controls = self._build_controls()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(controls.sizeHint().width() + 24)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        session.subscribe(self._on_session_event)
        self._load_settings_into_widgets()
        self._update_geometry_label()
        self._update_mask_label()

    # -- construction ------------------------------------------------------

    def _spin(self, low, high, decimals, step, tooltip="") -> QtWidgets.QDoubleSpinBox:
        spin = TypedDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setKeyboardTracking(False)
        if tooltip:
            spin.setToolTip(tooltip)
        spin.valueChanged.connect(self._on_settings_edited)
        return spin

    @staticmethod
    def _row(*widgets) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        box = QtWidgets.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for widget in widgets:
            box.addWidget(widget)
        return container

    def _button(self, text, handler, tooltip="") -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.clicked.connect(handler)
        if tooltip:
            button.setToolTip(tooltip)
        return button

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        # Setup ------------------------------------------------------------
        setup_group = QtWidgets.QGroupBox("Setup")
        setup_layout = QtWidgets.QVBoxLayout(setup_group)
        self._geometry_label = QtWidgets.QLabel()
        self._geometry_label.setWordWrap(True)
        self._geometry_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        setup_layout.addWidget(self._geometry_label)
        self._maps_label = QtWidgets.QLabel()
        self._maps_label.setWordWrap(True)
        self._maps_label.setToolTip(
            "The q map, solid-angle correction map and q-index map are computed from the "
            "geometry and q bins, and recomputed automatically when those change. "
            "Save setup writes them into the .mat file.")
        setup_layout.addWidget(self._maps_label)
        setup_layout.addWidget(self._button(
            "Show maps…", self.show_maps,
            "q map, correction map, q-index map, mask, the pixels actually used, and the "
            "mask over the image — to check a setup before converting"))
        setup_layout.addWidget(self._row(
            self._button("Load setup…", self._on_load_setup,
                         "Read a MATLAB/pySAXSproc setup .mat: geometry, mask, q bins, corrections"),
            self._button("Save setup…", self._on_save_setup,
                         "Write a qCalibration-compatible setup .mat plus SetupFiles/"),
        ))
        layout.addWidget(setup_group)

        # Q bins -----------------------------------------------------------
        q_group = QtWidgets.QGroupBox("q bins")
        q_form = QtWidgets.QFormLayout(q_group)
        self._mode_box = QtWidgets.QComboBox()
        self._mode_box.addItems(Q_MODES)
        self._mode_box.currentTextChanged.connect(self._on_mode_changed)
        q_form.addRow("Spacing", self._mode_box)
        self._auto_range_check = QtWidgets.QCheckBox("Full detector q range")
        self._auto_range_check.toggled.connect(self._on_settings_edited)
        q_form.addRow(self._auto_range_check)
        self._q_min_spin = self._spin(0.0, 100.0, 5, 0.001)
        self._q_max_spin = self._spin(0.0, 100.0, 5, 0.01)
        q_form.addRow("q min (Å⁻¹)", self._q_min_spin)
        q_form.addRow("q max (Å⁻¹)", self._q_max_spin)
        self._q_num_spin = TypedSpinBox()
        self._q_num_spin.setRange(2, 100000)
        self._q_num_spin.setKeyboardTracking(False)
        self._q_num_spin.valueChanged.connect(self._on_settings_edited)
        q_form.addRow("Points", self._q_num_spin)
        self._comb_labels: list[QtWidgets.QLabel] = []
        self._comb_spins: list[QtWidgets.QDoubleSpinBox] = []
        for index in range(5):
            label = QtWidgets.QLabel(COMB_LABELS["CombLinear"][index])
            spin = self._spin(-100.0, 100000.0, 5, 0.001)
            self._comb_labels.append(label)
            self._comb_spins.append(spin)
            q_form.addRow(label, spin)
        self._q_summary = QtWidgets.QLabel()
        self._q_summary.setWordWrap(True)
        q_form.addRow(self._q_summary)
        layout.addWidget(q_group)

        # Mask & sector ----------------------------------------------------
        sector_group = QtWidgets.QGroupBox("Mask and sector")
        sector_form = QtWidgets.QFormLayout(sector_group)
        self._mask_label = QtWidgets.QLabel()
        self._mask_label.setWordWrap(True)
        sector_form.addRow(self._mask_label)
        sector_form.addRow(self._row(
            self._button("Load mask…", self._on_load_mask,
                         "Use a mask file (BMP/TIFF, non-zero = good). It becomes the "
                         "shared mask, editable in the Mask tab."),
            self._button("No mask", self._on_clear_mask, "Use every pixel"),
        ))
        self._sector_check = QtWidgets.QCheckBox("Sector average")
        self._sector_check.setToolTip("Use only part of the ring: the wedge from 'from' to "
                                      "'to', anticlockwise, angles measured from +x on screen")
        self._sector_check.toggled.connect(self._on_settings_edited)
        sector_form.addRow(self._sector_check)
        self._sector_start_spin = self._spin(-360.0, 360.0, 1, 5.0)
        self._sector_end_spin = self._spin(-360.0, 360.0, 1, 5.0)
        sector_form.addRow("From (°)", self._sector_start_spin)
        sector_form.addRow("To (°)", self._sector_end_spin)
        self._sector_exclude_check = QtWidgets.QCheckBox("Exclude the wedge instead")
        self._sector_exclude_check.toggled.connect(self._on_settings_edited)
        sector_form.addRow(self._sector_exclude_check)
        layout.addWidget(sector_group)

        # Intensity --------------------------------------------------------
        intensity_group = QtWidgets.QGroupBox("Intensity")
        intensity_form = QtWidgets.QFormLayout(intensity_group)
        self._offset_spin = self._spin(-1e9, 1e9, 3, 1.0, "Subtracted from every pixel")
        intensity_form.addRow("Offset", self._offset_spin)
        self._low_spin = self._spin(-1e12, 1e12, 1, 1.0, "Pixels at or below this are ignored")
        self._high_spin = self._spin(-1e12, 1e12, 0, 1000.0, "Pixels at or above this are ignored")
        intensity_form.addRow("Valid counts", self._row(
            self._low_spin, QtWidgets.QLabel("to"), self._high_spin))
        self._abs_spin = self._spin(0.0, 1e15, 6, 0.1, "Absolute-intensity scale factor")
        intensity_form.addRow("Abs. coefficient", self._abs_spin)
        self._normalize_check = QtWidgets.QCheckBox("Divide by transmitted flux (It)")
        self._normalize_check.setToolTip(
            "It from the image's .meta log (../Log/L<name>.meta) or HDF5 header")
        self._normalize_check.toggled.connect(self._on_settings_edited)
        intensity_form.addRow(self._normalize_check)
        self._error_box = QtWidgets.QComboBox()
        self._error_box.addItems(ERROR_MODELS)
        self._error_box.setToolTip(
            "Error of I(q) written to the .dat:\n"
            "SEM: standard error of the mean, from the pixel scatter in each q bin "
            "(MATLAB's batch output). Works for any detector, but counts real variation "
            "inside a bin (wide bins, anisotropy) as noise.\n"
            "Poisson: photon-counting noise, sqrt(raw counts)/N. For Pilatus/Eiger raw "
            "counts; not for CCD or flat-panel detectors.\n"
            "Poisson + gain: for CCD / flat-panel detectors, using the gain and read "
            "noise below (offset = dark level). See the README for measuring them.")
        self._error_box.currentTextChanged.connect(self._on_settings_edited)
        intensity_form.addRow("I(q) error", self._error_box)
        self._gain_spin = self._spin(0.0, 1e6, 4, 0.1,
                                     "Detector gain, ADU per photon (see README: "
                                     "Measuring detector gain and read noise)")
        self._read_noise_spin = self._spin(0.0, 1e6, 3, 0.1,
                                           "Read noise, ADU rms (see README)")
        intensity_form.addRow("Gain (ADU/photon)", self._gain_spin)
        intensity_form.addRow("Read noise (ADU)", self._read_noise_spin)
        layout.addWidget(intensity_group)

        # Absolute intensity calibration -----------------------------------
        absint_group = QtWidgets.QGroupBox("Absolute intensity calibration")
        absint_form = QtWidgets.QFormLayout(absint_group)
        self._standard_box = QtWidgets.QComboBox()
        self._standard_box.addItems(ABS_INT_STANDARDS)
        self._standard_box.setToolTip("Recorded in the .dat header and setup file")
        self._standard_box.currentTextChanged.connect(self._on_standard_changed)
        absint_form.addRow("Standard", self._standard_box)
        self._cal_q_min_spin = TypedDoubleSpinBox()
        self._cal_q_max_spin = TypedDoubleSpinBox()
        for spin in (self._cal_q_min_spin, self._cal_q_max_spin):
            spin.setRange(0.0, 100.0)
            spin.setDecimals(4)
            spin.setSingleStep(0.01)
        absint_form.addRow("q range", self._row(
            self._cal_q_min_spin, QtWidgets.QLabel("to"), self._cal_q_max_spin))
        self._calibrate_last_button = self._button(
            "From last profile", self.calibrate_from_last,
            "Use the most recently converted image as the standard's measurement")
        absint_form.addRow(self._row(
            self._calibrate_last_button,
            self._button("From .dat file…", self._on_calibrate_from_file,
                         "Use a 1-D file of the standard, made with this setup"),
        ))
        self._calibration_label = QtWidgets.QLabel(
            "Measure water or glassy carbon with this setup, then calibrate.")
        self._calibration_label.setWordWrap(True)
        absint_form.addRow(self._calibration_label)
        layout.addWidget(absint_group)

        # Display ----------------------------------------------------------
        display_group = QtWidgets.QGroupBox("Display")
        display_form = QtWidgets.QFormLayout(display_group)
        self._scaling_box = QtWidgets.QComboBox()
        self._scaling_box.addItems(SCALINGS)
        self._scaling_box.setCurrentText(self.canvas.scaling)
        self._scaling_box.currentTextChanged.connect(self._on_scaling_changed)
        display_form.addRow("Scale", self._scaling_box)
        self._display_low_spin = TypedDoubleSpinBox()
        self._display_high_spin = TypedDoubleSpinBox()
        for spin in (self._display_low_spin, self._display_high_spin):
            spin.setRange(-1e12, 1e12)
            spin.setDecimals(3)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._on_display_limits_edited)
        display_form.addRow("Min / Max", self._row(self._display_low_spin,
                                                   self._display_high_spin))
        display_form.addRow(self._button(
            "Auto scale", self._on_autoscale, "Fit Min/Max to the image (1st–99.5th percentile)"))
        layout.addWidget(display_group)
        self._sync_limit_spins()

        # Output & run -----------------------------------------------------
        run_group = QtWidgets.QGroupBox("Convert")
        run_layout = QtWidgets.QVBoxLayout(run_group)
        self._folder_edit = QtWidgets.QLineEdit()
        self._folder_edit.setPlaceholderText("'Averaged' folder beside each image")
        self._folder_edit.editingFinished.connect(self._on_settings_edited)
        run_layout.addWidget(QtWidgets.QLabel("Output folder"))
        run_layout.addWidget(self._row(
            self._folder_edit, self._button("…", self._on_choose_folder)))
        # Current image: a quick look, so plot by default and write on request.
        self._current_button = self._button(
            "Convert current image", self.convert_current,
            "The image shown in the Viewer (every frame of a stack)")
        run_layout.addWidget(self._current_button)
        self._write_current_check = QtWidgets.QCheckBox("Write .dat")
        self._write_current_check.setChecked(False)
        self._plot_current_check = QtWidgets.QCheckBox("Plot the 1D")
        self._plot_current_check.setChecked(True)
        run_layout.addWidget(self._row(self._plot_current_check, self._write_current_check))

        # Files: production runs, always written, plotted only on request
        # (plotting thousands of curves would slow the run for no benefit).
        self._files_button = self._button(
            "Convert files…", self.convert_files_dialog,
            "Pick any number of files. They are converted oldest first (by file "
            "time); each gets a .dat in the output folder")
        run_layout.addWidget(self._files_button)
        self._plot_batch_check = QtWidgets.QCheckBox("Plot each 1D")
        self._plot_batch_check.setToolTip(
            f"Plot every converted profile (the plot keeps the last {PLOT_HISTORY})")
        self._plot_batch_check.setChecked(False)
        run_layout.addWidget(self._plot_batch_check)
        self._parallel_check = QtWidgets.QCheckBox("Run in parallel")
        self._parallel_check.setToolTip(
            "Convert several files at once in separate processes. Starting the "
            "workers takes a few seconds, so small batches (fewer than "
            f"{PARALLEL_MIN_FILES_PER_WORKER} files per worker) still run one at a time.")
        self._workers_spin = TypedSpinBox()
        self._workers_spin.setRange(2, max(2, os.cpu_count() or 2))
        self._workers_spin.setValue(DEFAULT_WORKERS)
        self._workers_spin.setToolTip(
            "Worker processes. Measured on an Eiger 9M: 4 → ×3.5, 8 → ×5, 12 → ×5.7 "
            "faster; beyond ~8 the disk and memory, not the CPU, set the pace.")
        self._workers_spin.setEnabled(False)
        self._parallel_check.toggled.connect(self._workers_spin.setEnabled)
        run_layout.addWidget(self._row(self._parallel_check, QtWidgets.QLabel("workers"),
                                       self._workers_spin))
        run_layout.addWidget(self._button("Clear plot", self.plot.clear))
        self._result_label = QtWidgets.QLabel("Nothing converted yet.")
        self._result_label.setWordWrap(True)
        run_layout.addWidget(self._result_label)
        layout.addWidget(run_group)

        # Progress -----------------------------------------------------------
        progress_group = QtWidgets.QGroupBox("Progress")
        progress_layout = QtWidgets.QVBoxLayout(progress_group)
        self._progress_bar = QtWidgets.QProgressBar()
        self._progress_bar.setFormat("%v / %m")
        self._progress_bar.setValue(0)
        progress_layout.addWidget(self._progress_bar)
        self._progress_label = QtWidgets.QLabel("Idle.")
        self._progress_label.setWordWrap(True)
        self._progress_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        progress_layout.addWidget(self._progress_label)
        self._progress_log = QtWidgets.QPlainTextEdit()
        self._progress_log.setReadOnly(True)
        self._progress_log.setMaximumBlockCount(5000)
        self._progress_log.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self._progress_log.setMinimumHeight(140)
        self._progress_log.setPlaceholderText("One line per file: #, name, It, time")
        progress_layout.addWidget(self._progress_log)
        self._stop_button = self._button("Stop", self._request_stop,
                                         "Stop after the file being converted")
        self._stop_button.setEnabled(False)
        progress_layout.addWidget(self._stop_button)
        layout.addWidget(progress_group)

        layout.addStretch(1)
        return panel

    # -- settings <-> widgets ----------------------------------------------

    @contextmanager
    def _suppressed(self):
        self._suppress_depth += 1
        try:
            yield
        finally:
            self._suppress_depth -= 1

    def _load_settings_into_widgets(self) -> None:
        s = self._session.conversion
        with self._suppressed():
            self._mode_box.setCurrentText(s.q_mode)
            self._auto_range_check.setChecked(s.q_range_auto)
            self._q_min_spin.setValue(s.q_min)
            self._q_max_spin.setValue(s.q_max)
            self._q_num_spin.setValue(int(s.q_num))
        self._show_mode_parameters()
        with self._suppressed():
            self._sector_check.setChecked(s.sector_on)
            self._sector_start_spin.setValue(s.sector_start)
            self._sector_end_spin.setValue(s.sector_end)
            self._sector_exclude_check.setChecked(s.sector_exclude)
            self._offset_spin.setValue(s.offset)
            self._low_spin.setValue(s.limits[0])
            self._high_spin.setValue(s.limits[1])
            self._abs_spin.setValue(s.abs_int_coeff)
            if self._standard_box.findText(s.abs_int_standard) < 0:
                self._standard_box.addItem(s.abs_int_standard)
            self._standard_box.setCurrentText(s.abs_int_standard)
            self._normalize_check.setChecked(s.normalize)
            self._error_box.setCurrentText(s.error_model)
            self._gain_spin.setValue(s.detector_gain)
            self._read_noise_spin.setValue(s.read_noise)
            self._folder_edit.setText(s.output_folder)
        self._update_mode_widgets()
        self._refresh_plan()

    def _read_widgets_into_settings(self) -> None:
        s = self._session.conversion
        s.q_mode = self._mode_box.currentText()
        s.q_range_auto = self._auto_range_check.isChecked()
        s.q_min = self._q_min_spin.value()
        s.q_max = self._q_max_spin.value()
        if s.q_mode in TYPED_POINT_MODES:
            s.q_num = self._q_num_spin.value()
        if s.q_mode in COMB_LABELS:
            s.comb = tuple(spin.value() for spin in self._comb_spins)
        s.sector_on = self._sector_check.isChecked()
        s.sector_start = self._sector_start_spin.value()
        s.sector_end = self._sector_end_spin.value()
        s.sector_exclude = self._sector_exclude_check.isChecked()
        s.offset = self._offset_spin.value()
        s.limits = (self._low_spin.value(), self._high_spin.value())
        s.abs_int_coeff = self._abs_spin.value()
        s.abs_int_standard = self._standard_box.currentText()
        s.normalize = self._normalize_check.isChecked()
        s.error_model = self._error_box.currentText()
        s.detector_gain = self._gain_spin.value()
        s.read_noise = self._read_noise_spin.value()
        s.output_folder = self._folder_edit.text().strip()

    def _update_mode_widgets(self) -> None:
        gain_model = self._error_box.currentText() == "Poisson + gain"
        self._gain_spin.setEnabled(gain_model)
        self._read_noise_spin.setEnabled(gain_model)
        mode = self._mode_box.currentText()
        auto = self._auto_range_check.isChecked()
        self._q_min_spin.setEnabled(not auto and mode != "Pixel")
        self._q_max_spin.setEnabled(not auto)
        self._q_num_spin.setEnabled(mode in TYPED_POINT_MODES)
        self._q_num_spin.setToolTip("" if mode in TYPED_POINT_MODES else
                                    "The number of q points these settings give")
        labels = COMB_LABELS.get(mode)
        for index, (label, spin) in enumerate(zip(self._comb_labels, self._comb_spins)):
            label.setVisible(labels is not None)
            spin.setVisible(labels is not None)
            if labels:
                label.setText(labels[index])
        sector = self._sector_check.isChecked()
        for widget in (self._sector_start_spin, self._sector_end_spin, self._sector_exclude_check):
            widget.setEnabled(sector)

    def _show_mode_parameters(self) -> None:
        """Put the current mode's own parameters into the fields.

        Each segmented mode keeps its own five numbers (ConversionSettings.
        combs); the fields are shared, so they are reloaded on every mode
        change rather than carried over -- CombLinear's dq1 must not become
        CombLogLinear's q2.
        """
        s = self._session.conversion
        counts = COMB_COUNT_FIELDS.get(s.q_mode, ())
        with self._suppressed():
            for index, (spin, value) in enumerate(zip(self._comb_spins, s.comb)):
                is_count = index in counts
                spin.setDecimals(0 if is_count else 5)
                spin.setSingleStep(1.0 if is_count else 0.001)
                spin.setMinimum(1.0 if is_count else -100.0)
                spin.setValue(value)
            if s.q_mode in TYPED_POINT_MODES:
                self._q_num_spin.setValue(int(s.q_num))

    def _on_mode_changed(self, mode: str) -> None:
        if self._suppress_depth:
            return
        self._session.conversion.q_mode = mode
        self._show_mode_parameters()
        self._on_settings_edited()

    def _on_settings_edited(self, *_args) -> None:
        if self._suppress_depth:
            return
        self._read_widgets_into_settings()
        self._update_mode_widgets()
        self._session.notify(EVENT_CONVERSION_CHANGED)
        self._refresh_plan()

    # -- display range --------------------------------------------------

    def _sync_limit_spins(self) -> None:
        low, high = self.canvas.limits
        with self._suppressed():
            self._display_low_spin.setValue(low)
            self._display_high_spin.setValue(high)

    def _on_display_limits_edited(self, _value=None) -> None:
        if self._suppress_depth:
            return
        self.canvas.set_limits(self._display_low_spin.value(), self._display_high_spin.value())

    def _on_autoscale(self) -> None:
        self.canvas.autoscale()
        self._sync_limit_spins()

    def _on_scaling_changed(self, scaling: str) -> None:
        self.canvas.set_scaling(scaling, rescale=True)   # old limits are in old units
        self._sync_limit_spins()

    # -- absolute intensity -----------------------------------------------

    def _on_standard_changed(self, standard: str) -> None:
        q_range = DEFAULT_Q_RANGES.get(standard)
        if q_range is not None:
            self._cal_q_min_spin.setValue(q_range[0])
            self._cal_q_max_spin.setValue(q_range[1])
        self._on_settings_edited()

    def calibrate_from_last(self) -> Calibration | None:
        if not self.last_results:
            self.status_message.emit("Convert an image of the standard first.")
            return None
        last = self.last_results[-1]
        # Exactly what was (or would be) written to the .dat: normalised by It
        # and already scaled by the coefficient in use, which is recorded so
        # the result is the total coefficient.
        curve = Curve(q=last.scaled.q, intensity=last.scaled.intensity,
                      applied_coefficient=last.abs_int_coeff, name=last.label)
        return self._calibrate(curve)

    def _on_calibrate_from_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "1-D data of the standard", self._start_folder(),
            "1-D data (*.dat *.avg *.txt);;All files (*)")
        if path:
            self.calibrate_from_file(path)

    def calibrate_from_file(self, path: str) -> Calibration | None:
        try:
            curve = read_curve(path)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Could not read data", str(exc))
            return None
        return self._calibrate(curve)

    def _calibrate(self, curve: Curve) -> Calibration | None:
        standard = self._standard_box.currentText()
        if standard not in DEFAULT_Q_RANGES:
            QtWidgets.QMessageBox.information(
                self, "Choose a standard", "Pick Water or Glassy Carbon as the standard first.")
            return None
        try:
            result = calibrate(standard, curve, self._cal_q_min_spin.value(),
                               self._cal_q_max_spin.value())
        except ValueError as exc:
            self._calibration_label.setText(f"<span style='color:#c33'>{exc}</span>")
            return None

        self._abs_spin.setValue(result.coefficient)   # -> settings, via its handler
        lines = [f"<b>Coefficient {result.coefficient:.6g}</b> from {curve.name or 'data'}",
                 f"{result.standard}, q {result.q_min:g}–{result.q_max:g} Å⁻¹, "
                 f"{result.points} points; {result.detail}"]
        if curve.applied_coefficient != 1.0:
            lines.append(f"(the data already included ×{curve.applied_coefficient:.6g}; "
                         f"this measurement alone gives ×{result.relative:.6g})")
        if result.spread > 0.1:
            lines.append("<span style='color:#c60'>Poor match to the standard (scatter "
                         f"{100 * result.spread:.0f} %) — check the q range and the data.</span>")
        self._calibration_label.setText("<br>".join(lines))

        scale = result.relative
        self.plot.add_curve(curve.q, curve.intensity * scale,
                            f"{curve.name or 'standard'} × {scale:.4g}", linestyle="-")
        model_label = "cubic fit" if result.standard == "Water" else "glassy carbon reference"
        self.plot.add_curve(result.model_q, result.model_intensity * (
            scale if result.standard == "Water" else 1.0), model_label,
            linestyle="--", color="black")
        self.status_message.emit(f"Absolute-intensity coefficient set to {result.coefficient:.6g}")
        return result

    # -- plan --------------------------------------------------------------

    def _shape(self) -> tuple[int, int] | None:
        image = self._session.image
        if image is not None:
            return tuple(image.frame_shape)
        g = self._session.geometry
        return (g.rows, g.columns) if g.rows and g.columns else None

    def _refresh_plan(self) -> ConversionPlan | None:
        """Rebuild what changed and update the summary and image overlay."""
        shape = self._shape()
        geometry = self._session.geometry
        if shape is None:
            self._plan, self._plan_error = None, "Load an image or a setup file."
        elif not (geometry.beam_x and geometry.beam_y) or geometry.sdd_mm <= 0:
            self._plan, self._plan_error = None, "Calibrate the detector (or load a setup) first."
        else:
            try:
                self._plan = build_plan(TiltGeometry.from_scattering(geometry),
                                        self._session.conversion, shape, self._plan)
                self._plan_error = ""
            except QArrayError as exc:
                self._plan, self._plan_error = None, str(exc)
        self._update_q_summary()
        self._draw_overlays()
        return self._plan

    def _update_q_summary(self) -> None:
        if self._plan is None:
            self._q_summary.setText(f"<span style='color:#c33'>{self._plan_error}</span>")
            self._maps_label.setText("Maps: <span style='color:#c33'>not ready</span> — "
                                     + self._plan_error)
            return
        rows, columns = self._plan.shape
        self._maps_label.setText(
            f"Maps: q, correction and q-index maps ready for {columns} × {rows} px, "
            f"{len(self._plan.q_array)} q bins <i>(kept up to date automatically)</i>")
        q = self._plan.q_array
        low, high = self._plan.q_range
        used = int(np.count_nonzero(self._plan.index_map >= 0))
        text = (f"{len(q)} points, q = {q[0]:.4g} – {q[-1]:.4g} Å⁻¹<br>"
                f"detector covers {low:.4g} – {high:.4g} Å⁻¹")
        if used < self._plan.index_map.size:
            text += f"<br>{self._plan.index_map.size - used:,} pixels fall outside the q range"
        self._q_summary.setText(text)
        if self._session.conversion.q_mode not in TYPED_POINT_MODES:
            # Points follows the segment settings: show the count they give.
            with self._suppressed():
                self._q_num_spin.setValue(len(q))
        if self._auto_range_check.isChecked():
            # Show the range that auto picked, as qCalibration filled it in.
            q_min, q_max = resolved_q_limits(self._session.conversion, self._plan.q_range)
            with self._suppressed():
                self._q_min_spin.setValue(q_min)
                self._q_max_spin.setValue(q_max)

    def _update_geometry_label(self) -> None:
        g = self._session.geometry
        if not (g.beam_x and g.beam_y):
            self._geometry_label.setText("No geometry yet — calibrate in the Calibration tab "
                                         "or load a setup.")
            return
        self._geometry_label.setText(
            f"{g.detector}, {g.energy_kev:.4g} keV<br>"
            f"beam ({g.beam_x:.2f}, {g.beam_y:.2f}) px, SDD {g.sdd_mm:.2f} mm, "
            f"yaw {g.yaw_deg:.3g}°<br><i>Geometry is shared with the Calibration tab.</i>")

    def _update_mask_label(self) -> None:
        mask, shape = self._session.mask, self._shape()
        if mask is not None and shape is not None and mask.shape != shape:
            self._mask_label.setText("<b>The mask does not fit this detector</b> — fix it in "
                                     "the Mask tab.")
        else:
            self._mask_label.setText("Mask: " + masks.mask_summary(mask)
                                     + "<br><i>Shared with the Mask tab.</i>")

    def _on_load_mask(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load mask", self._start_folder(),
            "Mask images (*.bmp *.tif *.tiff *.png);;All files (*)")
        if path:
            self.load_mask_file(path)

    def load_mask_file(self, path: str) -> bool:
        try:
            mask = read_mask(path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(self, "Could not read mask", str(exc))
            return False
        shape = self._shape()
        if shape is not None and mask.shape != shape:
            QtWidgets.QMessageBox.warning(
                self, "Mask does not fit",
                f"The mask is {mask.shape[1]} × {mask.shape[0]} px but the detector is "
                f"{shape[1]} × {shape[0]} px.")
            return False
        self._session.mask = mask
        self._session.notify(EVENT_MASK_CHANGED)
        self.status_message.emit(f"Mask loaded: {os.path.basename(path)}")
        return True

    def _on_clear_mask(self) -> None:
        self._session.mask = None
        self._session.notify(EVENT_MASK_CHANGED)

    # -- setup files -------------------------------------------------------

    def _start_folder(self) -> str:
        return self._session.start_directory()

    def _on_load_setup(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load setup", self._start_folder(), "Setup files (*.mat);;All files (*)")
        if path:
            self.load_setup_file(path)

    def load_setup_file(self, path: str) -> bool:
        try:
            loaded = load_setup(path, self._session.geometry)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(
                self, "Could not read setup",
                f"{os.path.basename(path)}\n\n{exc}\n\n{traceback.format_exc()}")
            return False
        self._session.conversion = loaded.settings
        image = self._session.image
        if loaded.mask is not None and (image is None or image.frame_shape == loaded.mask.shape):
            self._session.mask = loaded.mask
            self._session.notify(EVENT_MASK_CHANGED)
        self._session.notify(EVENT_GEOMETRY_CHANGED)
        self._session.notify(EVENT_CONVERSION_CHANGED)
        self._plan = None
        self._load_settings_into_widgets()
        self._update_geometry_label()
        self._update_mask_label()
        message = f"Loaded {loaded.variable} from {os.path.basename(path)}"
        if loaded.notes:
            message += " — " + "; ".join(loaded.notes)
        self.status_message.emit(message)
        return True

    def _on_save_setup(self) -> None:
        g = self._session.geometry
        default = {"waxs": "waxssetup.mat", "laxs": "PEsetup.mat"}.get(g.mat_variable_name,
                                                                      "saxssetup.mat")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save setup", os.path.join(self._start_folder(), default),
            "Setup files (*.mat)")
        if path:
            self.save_setup_file(path)

    def save_setup_file(self, path: str) -> list[str]:
        plan = self._refresh_plan()
        if plan is None:
            QtWidgets.QMessageBox.warning(self, "Cannot save setup", self._plan_error)
            return []
        try:
            mask = self._usable_mask(plan)
            written = save_setup(path, self._session.geometry, self._session.conversion,
                                 mask, plan)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Could not save setup",
                                           f"{exc}\n\n{traceback.format_exc()}")
            return []
        self.status_message.emit(f"Setup saved: {path} (+ SetupFiles/)")
        return written

    def _usable_mask(self, plan: ConversionPlan) -> np.ndarray | None:
        mask = self._session.mask
        if mask is not None and mask.shape != plan.shape:
            raise ValueError("The mask does not fit this detector; fix it in the Mask tab.")
        return mask

    # -- maps window -------------------------------------------------------

    def _ensure_maps_window(self) -> MapsWindow:
        if self.maps_window is None:
            self.maps_window = MapsWindow(self.show_maps, self._on_show_file_maps, self)
        self.maps_window.show()
        self.maps_window.raise_()
        return self.maps_window

    def _raw_frame(self) -> np.ndarray | None:
        image = self._session.image
        return image.frame(self._session.frame_index) if image is not None else None

    def show_maps(self) -> MapsWindow | None:
        """Open (or refresh) the maps window with the maps in use now."""
        plan = self._refresh_plan()
        window = self._ensure_maps_window()
        if plan is None:
            window.show_panels([], f"<b>Maps not ready:</b> {self._plan_error}")
            return window
        mask = self._session.mask
        note = ""
        if mask is not None and mask.shape != plan.shape:
            note = (" <b style='color:#c33'>The mask does not fit the detector and is "
                    "not used.</b>")
            mask = None
        g = self._session.geometry
        rows, columns = plan.shape
        window.show_panels(
            panels_for_plan(plan, mask, self._raw_frame()),
            f"<b>Current maps</b> — what Save setup writes. {g.detector}, {columns} × {rows} px, "
            f"beam ({g.beam_x:.2f}, {g.beam_y:.2f}), SDD {g.sdd_mm:.2f} mm, "
            f"yaw {g.yaw_deg:.3g}°, {g.energy_kev:.4g} keV.{note}")
        return window

    def _on_show_file_maps(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Setup file to inspect", self._start_folder(),
            "Setup files (*.mat);;All files (*)")
        if path:
            self.show_setup_file_maps(path)

    def show_setup_file_maps(self, path: str) -> MapsWindow | None:
        """Show the maps stored in a setup file, without loading it."""
        try:
            variable, fields = read_setup_mat(path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(self, "Could not read setup",
                                           f"{os.path.basename(path)}\n\n{exc}")
            return None
        window = self._ensure_maps_window()
        frame = self._raw_frame()
        report = []
        for name in ("qMap", "qCMap", "qRMap", "qArray", "mask"):
            value = fields.get(name)
            if not isinstance(value, np.ndarray) or value.size == 0:
                report.append(f"<b style='color:#c33'>{name} missing</b>")
            elif value.ndim == 2 and min(value.shape) > 1:
                fits = frame is None or value.shape == frame.shape
                size = f"{value.shape[1]} × {value.shape[0]}"
                report.append(f"{name} {size}" + ("" if fits else
                              " <b style='color:#c33'>(≠ image size)</b>"))
            else:
                report.append(f"{name} ({value.size} values)")
        window.show_panels(
            panels_for_setup_fields(fields, frame),
            f"<b>Stored in {os.path.basename(path)}</b> ({variable}) — not loaded. "
            + "; ".join(report))
        return window

    def _on_choose_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Output folder", self._folder_edit.text() or self._start_folder())
        if folder:
            self._folder_edit.setText(folder)
            self._on_settings_edited()

    # -- converting --------------------------------------------------------

    def _ready_plan(self) -> ConversionPlan | None:
        plan = self._refresh_plan()
        if plan is None:
            QtWidgets.QMessageBox.warning(self, "Not ready to convert", self._plan_error)
        return plan

    def convert_current(self) -> list[ConversionResult]:
        image = self._session.image
        if image is None:
            self.status_message.emit("Load an image in the Viewer first.")
            return []
        plan = self._ready_plan()
        if plan is None:
            return []
        geometry, settings = self._session.geometry, self._session.conversion
        try:
            results = convert_loaded(image, self._usable_mask(plan), plan, settings,
                                     geometry.energy_kev)
            if self._write_current_check.isChecked() and image.path:
                for result in results:
                    result.output_path = output_path_for(
                        image.path, settings, result.frame_index, result.n_frames)
                    write_dat(result.output_path, result, geometry, settings)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Conversion failed",
                                           f"{exc}\n\n{traceback.format_exc()}")
            return []
        self._show_results(results, plot=self._plot_current_check.isChecked())
        return results

    def convert_files_dialog(self) -> None:
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Convert files", self._start_folder(),
            "Images (*.tif *.tiff *.h5 *.hdf5 *.hdf *.nxs);;All files (*)")
        if paths:
            self.convert_paths(paths)

    def convert_paths(self, paths: list[str]) -> list[ConversionResult]:
        """Convert files oldest first, reporting progress file by file."""
        plan = self._ready_plan()
        if plan is None:
            return []
        geometry, settings = self._session.geometry, self._session.conversion
        try:
            mask = self._usable_mask(plan)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Not ready to convert", str(exc))
            return []

        ordered = sort_by_time(paths)
        total = len(ordered)
        workers = self._workers_spin.value() if self._parallel_check.isChecked() else 1
        parallel = workers > 1 and total >= workers * PARALLEL_MIN_FILES_PER_WORKER
        self._batch = _Batch(total=total, plot=self._plot_batch_check.isChecked())
        self._begin_batch(total)
        if ordered:
            self._log(f"{total} file(s), oldest first: {os.path.basename(ordered[0])} ... "
                      f"{os.path.basename(ordered[-1])}")
        if workers > 1 and not parallel:
            self._log(f"Only {total} file(s): converting one at a time "
                      f"(worker start-up would cost more than it saves).")
        try:
            if parallel:
                self._convert_parallel(ordered, workers, plan, mask, geometry, settings)
            else:
                self._convert_sequential(ordered, plan, mask, geometry, settings)
        finally:
            self._end_batch()
        batch = self._batch
        results = [r for _, group in sorted(batch.converted.items()) for r in group]
        elapsed = time.perf_counter() - batch.started
        self._log(f"Finished: {len(results)} profile(s) from {batch.done} file(s), "
                  f"{len(batch.failures)} failed, {_clock(elapsed)}"
                  + (f" with {workers} workers." if parallel else "."))
        self._show_results(results, batch.failures, plot=False)
        return results

    def _convert_sequential(self, ordered, plan, mask, geometry, settings) -> None:
        for number, path in enumerate(ordered, start=1):
            if self._stop_requested:
                self._log(f"Stopped by user after {self._batch.done} of {self._batch.total}.")
                return
            if self._skip_master(number, path):
                continue
            tick = time.perf_counter()
            try:
                converted = convert_file(path, mask, plan, settings, geometry,
                                         self._session.image_operation)
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop a batch
                self._file_failed(number, path, exc)
            else:
                self._file_done(number, path, converted, time.perf_counter() - tick)
            QtWidgets.QApplication.processEvents()

    def _convert_parallel(self, ordered, workers, plan, mask, geometry, settings) -> None:
        from concurrent.futures import FIRST_COMPLETED, wait

        self._progress_label.setText(f"Starting {workers} worker processes...")
        self._log(f"Running in parallel with {workers} worker processes.")
        QtWidgets.QApplication.processEvents()
        with start_workers(workers, geometry, plan, settings, mask,
                           self._session.image_operation) as pool:
            pending = {}
            for number, path in enumerate(ordered, start=1):
                if not self._skip_master(number, path):
                    pending[pool.submit(convert_in_worker, path)] = (number, path)
            stopping = False
            while pending:
                # Short waits keep the window responsive (and Stop clickable).
                finished, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                for future in finished:
                    number, path = pending.pop(future)
                    if future.cancelled():
                        continue
                    try:
                        converted, seconds = future.result()
                    except Exception as exc:  # noqa: BLE001
                        self._file_failed(number, path, exc)
                    else:
                        self._file_done(number, path, converted, seconds)
                QtWidgets.QApplication.processEvents()
                if self._stop_requested and not stopping:
                    stopping = True
                    cancelled = sum(future.cancel() for future in pending)
                    self._log(f"Stop requested: {cancelled} file(s) not started; "
                              f"waiting for the ones in progress.")

    # -- per-file bookkeeping, shared by both loops -----------------------

    def _skip_master(self, number: int, path: str) -> bool:
        name = os.path.basename(path)
        if "master" not in name.lower():
            return False
        self._batch.failures.append(f"{name}: Eiger master file, skipped")
        self._log(f"#{number}/{self._batch.total}  {name}  skipped (Eiger master file)")
        self._tick(name, [], 0.0)
        return True

    def _file_failed(self, number: int, path: str, exc: Exception) -> None:
        name = os.path.basename(path)
        self._batch.failures.append(f"{name}: {exc}")
        self._log(f"#{number}/{self._batch.total}  {name}  FAILED: {exc}")
        self._tick(name, [], 0.0)

    def _file_done(self, number: int, path: str, converted, seconds: float) -> None:
        name = os.path.basename(path)
        self._batch.converted[number] = converted
        if self._batch.plot:
            for result in converted:
                self.plot.add(result)
        self._log(f"#{number}/{self._batch.total}  {name}  "
                  f"{self._flux_text(converted)}  {seconds:.2f} s")
        self._tick(name, converted, seconds)

    def _tick(self, name: str, converted, seconds: float) -> None:
        batch = self._batch
        batch.done += 1
        self._report_progress(batch.done, batch.total, name, converted, seconds,
                              time.perf_counter() - batch.started, len(batch.failures))

    # -- progress reporting -------------------------------------------------

    def _flux_text(self, converted: list[ConversionResult]) -> str:
        """It (and I0) of a converted file, for the log and the progress box."""
        if not converted:
            return "no frames"
        meta = converted[-1].metadata
        frames = f"{len(converted)} frames, " if len(converted) > 1 else ""
        if meta.transmitted:
            text = f"It = {meta.transmitted:.6g}"
            if meta.incident:
                text += f", I0 = {meta.incident:.6g}"
            return f"{frames}{text} ({meta.source})"
        if not self._session.conversion.normalize:
            return f"{frames}It: normalisation off"
        return f"{frames}It: not found, not normalised"

    def _begin_batch(self, total: int) -> None:
        self.batch_running = True
        self._stop_requested = False
        self._progress_log.clear()
        self._progress_bar.setRange(0, max(total, 1))
        self._progress_bar.setValue(0)
        self._progress_label.setText(f"Starting {total} file(s)...")
        for button in (self._current_button, self._files_button):
            button.setEnabled(False)
        self._stop_button.setEnabled(True)

    def _end_batch(self) -> None:
        self.batch_running = False
        for button in (self._current_button, self._files_button):
            button.setEnabled(True)
        self._stop_button.setEnabled(False)

    def _request_stop(self) -> None:
        self._stop_requested = True
        self._stop_button.setEnabled(False)
        self._progress_label.setText(self._progress_label.text() + "<br><b>Stopping...</b>")

    def _log(self, line: str) -> None:
        self._progress_log.appendPlainText(line)

    def _report_progress(self, number: int, total: int, name: str,
                         converted: list[ConversionResult], file_seconds: float,
                         elapsed: float, failed: int) -> None:
        self._progress_bar.setValue(number)
        remaining = elapsed / number * (total - number) if number else 0.0
        lines = [f"<b>#{number} / {total}</b> — {name}"]
        if converted:
            lines.append(self._flux_text(converted))
            exposure = converted[-1].metadata.exposure_s
            if exposure:
                lines.append(f"exposure {exposure:.4g} s")
        lines.append(f"this file {file_seconds:.2f} s; elapsed {_clock(elapsed)}; "
                     f"remaining ≈ {_clock(remaining)}")
        if failed:
            lines.append(f"<span style='color:#c33'>{failed} failed so far</span>")
        self._progress_label.setText("<br>".join(lines))

    def _show_results(self, results: list[ConversionResult], failures: list[str] = (),
                      plot: bool = True) -> None:
        self.last_results = results
        if plot:
            for result in results[-PLOT_HISTORY:]:
                self.plot.add(result)
        lines = []
        if results:
            last = results[-1]
            folders = sorted({os.path.dirname(r.output_path) for r in results if r.output_path})
            lines.append(f"<b>{len(results)}</b> profile(s) converted.")
            if folders:
                lines.append("Written to " + ", ".join(folders))
            if last.normalized:
                lines.append(f"Last: It = {last.metadata.transmitted:.6g} "
                             f"(from {last.metadata.source})")
            elif self._session.conversion.normalize:
                lines.append("<span style='color:#c60'>No It found for the last image — "
                             "intensities not normalised.</span>")
        if failures:
            lines.append(f"<span style='color:#c33'><b>{len(failures)} failed:</b><br>"
                         + "<br>".join(failures[:10]) + "</span>")
        self._result_label.setText("<br>".join(lines) or "Nothing converted.")
        if results:
            self.status_message.emit(f"Converted {len(results)} profile(s).")

    # -- drawing -----------------------------------------------------------

    def _draw_overlays(self) -> None:
        shape = self._shown_shape
        plan = self._plan
        if shape is None or plan is None or plan.shape != shape:
            self.canvas.set_image_overlay("unused", None)
            self.canvas.set_overlay("sector", [])
            return
        mask = self._session.mask if (self._session.mask is not None
                                      and self._session.mask.shape == shape) else None
        effective = plan.effective_mask(mask)
        unused = plan.index_map < 0
        if effective is not None:
            unused |= effective <= 0
        if unused.any():
            rgba = np.zeros((*shape, 4), dtype=np.uint8)
            rgba[unused] = UNUSED_RGBA
            self.canvas.set_image_overlay("unused", rgba)
        else:
            self.canvas.set_image_overlay("unused", None)

        s = self._session.conversion
        if s.sector_on:
            g = plan.geometry
            reach = 2.0 * float(np.hypot(*shape))
            lines = []
            for angle in (s.sector_start, s.sector_end):
                rad = np.deg2rad(angle)
                # Geometry is 1-based; the canvas is 0-based.
                x0, y0 = g.beam_x - 1.0, g.beam_y - 1.0
                lines.append(dict(x=[x0, x0 + reach * np.cos(rad)],
                                  y=[y0, y0 + reach * np.sin(rad)], **SECTOR_STYLE))
            self.canvas.set_overlay("sector", lines)
        else:
            self.canvas.set_overlay("sector", [])

    def _refresh_image(self) -> None:
        image = self._session.image
        frame = image.frame(self._session.frame_index) if image is not None else None
        shape = None if frame is None else frame.shape
        same = shape is not None and shape == self._shown_shape
        # Colour limits are kept across images, as in the Viewer: the page
        # opens on log 0-5 (DEFAULT_LIMITS) and keeps whatever Min/Max the
        # user sets; Auto scale is a one-off fit.  Only the view resets.
        self.canvas.set_image(frame, keep_view=same, keep_limits=True)
        self._sync_limit_spins()
        if frame is not None and not same:
            self.canvas.reset_view()
        self._shown_shape = shape
        self._image_dirty = False
        self.canvas.set_title(image.name if image is not None else "")
        self._refresh_plan()

    def _on_session_event(self, event: str) -> None:
        if event in (EVENT_IMAGE_LOADED, EVENT_FRAME_CHANGED):
            self._image_dirty = True
            self._update_mask_label()
            if self.isVisible():
                self._refresh_image()
        elif event == EVENT_GEOMETRY_CHANGED:
            self._update_geometry_label()
            if self.isVisible():
                self._refresh_plan()
        elif event == EVENT_MASK_CHANGED:
            self._update_mask_label()
            if self.isVisible():
                self._draw_overlays()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._image_dirty:
            self._refresh_image()
        else:
            self._refresh_plan()
