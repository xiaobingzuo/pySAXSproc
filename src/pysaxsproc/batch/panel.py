"""The 1D Batch Process tab -- batch SAXS/WAXS processing of a serial1 sequence (Phase 6).

Left: folders, the serial1 sequence, outlier and analysis options, the ATSAS
folder, the report name, Run/Stop and the Messages box.  Right: one row per
processed serial (filled as the run goes) and, below it, the averaging and
radiation-damage figure of the selected serial.  The subtraction, Guinier and
P(r) figures are shown in a separate window (:class:`FigureWindow`).  While
the batch runs, both follow the latest serial (*Follow the latest serial*);
clicking a row shows that serial.  **Preview** lists what the sequence will
process before running it.

The work runs in a QThread (:class:`BatchWorker`) calling
:func:`pysaxsproc.batch.pipeline.run_batch`; the window stays usable and
**Stop** ends the run after the current serial.
"""

from __future__ import annotations

import datetime
import html
import os

from ..model.session import Session
from ..viewer.qtcompat import QtCore, QtGui, QtWidgets
from ..viewer.typed_spin import TypedDoubleSpinBox, TypedSpinBox
from .atsas import PDDF_Q_MAX, check_atsas, find_atsas
from .outliers import METHODS, OutlierParams
from .pipeline import (
    DEFAULT_REPORT,
    DEFAULT_WORKERS,
    PARALLEL_MIN_SERIALS_PER_WORKER,
    BatchSettings,
    SerialResult,
    run_batch,
)
from .serials import index_folder, is_background, parse_serials

MESSAGE_COLOURS = {"warn": "#c86400", "error": "#c8281e"}
COLUMNS = ["Serial", "Name", "Type", "Shots", "Outliers", "Background", "Rg (Å)", "I(0)", "Dmax (Å)", "Damage"]
KEY_ATSAS = "batch/atsas_bin"
KEY_REPORT = "batch/report_name"
KEY_SERIALS = "batch/serials"


def is_embedded_figure(path: str) -> bool:
    """Averaging / damage figures go in the tab; the rest in the figure window."""
    return path.endswith("_avg.png")


class ScaledImage(QtWidgets.QLabel):
    """A PNG scaled to fit, keeping its aspect ratio, rescaled on resize."""

    def __init__(self, placeholder: str = "", parent=None) -> None:
        super().__init__(placeholder, parent)
        self.placeholder = placeholder
        self.pixmap_full: QtGui.QPixmap | None = None
        self.path = ""
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 120)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Ignored)

    def show_file(self, path: str, missing_text: str = "") -> None:
        if path and os.path.isfile(path):
            self.path = path
            self.pixmap_full = QtGui.QPixmap(path)
            self._rescale()
        else:
            self.path = ""
            self.pixmap_full = None
            self.setPixmap(QtGui.QPixmap())
            self.setText(missing_text or self.placeholder)

    def _rescale(self) -> None:
        if self.pixmap_full is not None and not self.pixmap_full.isNull():
            self.setPixmap(self.pixmap_full.scaled(self.size(), QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                                   QtCore.Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._rescale()


class FigureWindow(QtWidgets.QWidget):
    """Detached window: background subtraction (top), Guinier | GNOM fit | P(r) (bottom)."""

    closed = QtCore.pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent, QtCore.Qt.WindowType.Window)
        self.setWindowTitle("Batch: subtraction, Guinier and P(r)")
        self.resize(1000, 760)
        layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("")
        self.title.setStyleSheet("font-weight: bold")
        layout.addWidget(self.title)
        self.subtraction = ScaledImage("Background subtraction appears here (samples only).")
        self.analysis = ScaledImage("Guinier and P(r) appear here (SAXS samples only).")
        layout.addWidget(self.subtraction, 1)
        layout.addWidget(self.analysis, 1)

    def show_result(self, result) -> None:
        self.title.setText(f"Serial {result.serial1}: {result.name}"
                           + (f"  —  background {result.background}" if result.background else
                              "  —  background" if result.role == "background" else ""))
        bsub = next((path for _c, path in result.figures if path.endswith("_bsub.png")), "")
        analysis = next((path for _c, path in result.figures if path.endswith("_analysis.png")), "")
        self.subtraction.show_file(bsub, "No subtraction for this serial"
                                   + (" (it is a background)." if result.role == "background" else "."))
        self.analysis.show_file(analysis, "No Guinier / P(r) for this serial.")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.closed.emit()
        super().closeEvent(event)


class BatchWorker(QtCore.QThread):
    progress = QtCore.pyqtSignal(int, int, str)
    serial_done = QtCore.pyqtSignal(object)
    run_done = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, settings: BatchSettings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            batch = run_batch(self.settings, on_progress=self.progress.emit,
                              on_result=self.serial_done.emit, should_stop=lambda: self._stop)
        except Exception as exc:          # reported in the GUI thread, never raised in Qt
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.run_done.emit(batch)


class BatchPanel(QtWidgets.QWidget):
    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, settings: QtCore.QSettings | None = None,
                 parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._settings = settings
        self.worker: BatchWorker | None = None
        self.results: list[SerialResult] = []
        self.last_run = None
        self.figure_window = FigureWindow(self)
        self.figure_window.closed.connect(self.figure_window_closed)
        self._window_closed_by_user = False

        controls = self._build_controls()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(min(controls.sizeHint().width() + 24, 420))

        right = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        right.addWidget(self._build_table())
        right.addWidget(self._build_figure_view())
        right.setSizes([300, 520])

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.addWidget(scroll)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 1000])
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    # -- construction --------------------------------------------------------

    @staticmethod
    def _row(*widgets) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        box = QtWidgets.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for widget in widgets:
            box.addWidget(widget)
        return container

    @staticmethod
    def _button(text, handler, tooltip="") -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.clicked.connect(handler)
        if tooltip:
            button.setToolTip(tooltip)
        return button

    def _setting(self, key: str, default: str) -> str:
        if self._settings is None:
            return default
        return str(self._settings.value(key, default) or default)

    def _store(self, key: str, value: str) -> None:
        if self._settings is not None:
            self._settings.setValue(key, value)
            self._settings.sync()

    def _folder_row(self, edit: QtWidgets.QLineEdit, title: str) -> QtWidgets.QWidget:
        return self._row(edit, self._button("…", lambda: self._choose_folder(edit, title)))

    def _spin(self, value: float, decimals: int, low: float, high: float, tooltip: str) -> TypedDoubleSpinBox:
        spin = TypedDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setValue(value)
        spin.setToolTip(tooltip)
        return spin

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        folders = QtWidgets.QGroupBox("Folders")
        form = QtWidgets.QVBoxLayout(folders)
        form.addWidget(self._button("Data folder…", self._on_choose_root,
                                    "The measurement folder: sets SAXS/Averaged, WAXS/Averaged "
                                    "and Processed below it"))
        self.saxs_edit = QtWidgets.QLineEdit()
        self.waxs_edit = QtWidgets.QLineEdit()
        self.processed_edit = QtWidgets.QLineEdit()
        for label, edit, title in (("1-D SAXS", self.saxs_edit, "SAXS 1-D folder"),
                                   ("1-D WAXS", self.waxs_edit, "WAXS 1-D folder"),
                                   ("Results (subtracted data, analysis, report)", self.processed_edit,
                                    "Results folder")):
            form.addWidget(QtWidgets.QLabel(label))
            form.addWidget(self._folder_row(edit, title))
        self.waxs_check = QtWidgets.QCheckBox("Process WAXS (average and subtract)")
        self.waxs_check.setChecked(True)
        form.addWidget(self.waxs_check)
        layout.addWidget(folders)

        sequence = QtWidgets.QGroupBox("Serial1 sequence")
        seq = QtWidgets.QVBoxLayout(sequence)
        self.serials_edit = QtWidgets.QLineEdit(self._setting(KEY_SERIALS, ""))
        self.serials_edit.setPlaceholderText("e.g. 1-5,8, 25-30, 12-15   or   1:5;8,25:30,12:15")
        self.serials_edit.setToolTip("Processed in this order. A name containing 'buf' or 'bkg' is the "
                                     "background for the following samples, until the next one.")
        self.serials_edit.textChanged.connect(self._update_sequence_label)
        seq.addWidget(self.serials_edit)
        self.sequence_label = QtWidgets.QLabel("")
        self.sequence_label.setWordWrap(True)
        seq.addWidget(self.sequence_label)
        seq.addWidget(self._button("Preview", self.preview, "List what the sequence will process"))
        layout.addWidget(sequence)

        outliers = QtWidgets.QGroupBox("Outliers before averaging")
        out = QtWidgets.QFormLayout(outliers)
        self.method_box = QtWidgets.QComboBox()
        for key, title in METHODS.items():
            self.method_box.addItem(title, key)
        out.addRow("Method", self.method_box)
        defaults = OutlierParams()
        self.q1_spin = self._spin(defaults.q1, 4, 0.0, 10.0, "Outliers are judged over q1 ≤ q ≤ q2 (Å⁻¹)")
        self.q2_spin = self._spin(defaults.q2, 4, 0.0, 10.0, "Outliers are judged over q1 ≤ q ≤ q2 (Å⁻¹)")
        out.addRow("q range", self._row(self.q1_spin, QtWidgets.QLabel("to"), self.q2_spin))
        self.severe_spin = self._spin(defaults.n_severe, 2, 1.0, 100.0,
                                      "Pass 1: shots beyond this many robust σ (1.4826·MAD) are severe "
                                      "outliers, removed before the second pass")
        self.nmad_spin = self._spin(defaults.n_mad, 2, 1.0, 50.0,
                                    "Pass 2: with the severe outliers gone, shots beyond this many robust σ "
                                    "of the remaining shots are minor outliers; larger = fewer outliers")
        out.addRow("Threshold, severe (×σ)", self.severe_spin)
        out.addRow("Threshold, minor (×σ)", self.nmad_spin)
        self.waxs_own_check = QtWidgets.QCheckBox("WAXS: own outlier test (default: SAXS outlier shots)")
        out.addRow(self.waxs_own_check)
        self.damage_check = QtWidgets.QCheckBox("Check radiation damage (I(low q) vs serial2)")
        self.damage_check.setChecked(True)
        out.addRow(self.damage_check)
        layout.addWidget(outliers)

        analysis = QtWidgets.QGroupBox("SAXS analysis (ATSAS)")
        ana = QtWidgets.QVBoxLayout(analysis)
        self.guinier_check = QtWidgets.QCheckBox("Guinier (autorg)")
        self.pddf_check = QtWidgets.QCheckBox("P(r) / PDDF (datgnom)")
        for box in (self.guinier_check, self.pddf_check):
            box.setChecked(True)
        ana.addWidget(self._row(self.guinier_check, self.pddf_check))
        self.pddf_qmax_spin = self._spin(PDDF_Q_MAX, 3, 0.01, 10.0,
                                         "Upper q of the P(r) (GNOM) fit, Å⁻¹; the lower q is autorg's "
                                         "first Guinier point")
        ana.addWidget(self._row(QtWidgets.QLabel("P(r) q max (Å⁻¹)"), self.pddf_qmax_spin,
                                QtWidgets.QLabel("q min: from autorg")))
        ana.addWidget(QtWidgets.QLabel("ATSAS bin folder"))
        self.atsas_edit = QtWidgets.QLineEdit(self._setting(KEY_ATSAS, "") or find_atsas())
        self.atsas_edit.setToolTip("Folder with autorg and datgnom; remembered")
        ana.addWidget(self._row(self.atsas_edit, self._button("…", self._on_choose_atsas),
                                self._button("Test", self.test_atsas, "Check that autorg and datgnom run")))
        layout.addWidget(analysis)

        report = QtWidgets.QGroupBox("Report")
        rep = QtWidgets.QFormLayout(report)
        self.report_edit = QtWidgets.QLineEdit(self._setting(KEY_REPORT, DEFAULT_REPORT))
        self.report_edit.setToolTip("Word report in the results folder (.doc needs Microsoft Word; "
                                    ".docx always works). An existing report is not overwritten: "
                                    "each run is appended to it.")
        rep.addRow("Word file", self.report_edit)
        self.figures_check = QtWidgets.QCheckBox("Save figures (PNG files, and in the report)")
        self.figures_check.setChecked(True)
        self.figures_check.setToolTip("Untick to save time: no figures are drawn, the report has the "
                                      "text and tables only")
        rep.addRow(self.figures_check)
        layout.addWidget(report)

        self.parallel_check = QtWidgets.QCheckBox("Run in parallel")
        self.parallel_check.setToolTip(
            "Backgrounds are found first (by name) and averaged in parallel, then every sample is "
            "processed in parallel with the background in force at its place in the sequence. "
            f"Results stay in sequence order. Fewer than {PARALLEL_MIN_SERIALS_PER_WORKER} serials per "
            "worker run one at a time (starting workers takes a few seconds).")
        self.workers_spin = TypedSpinBox()
        self.workers_spin.setRange(2, max(2, os.cpu_count() or 2))
        self.workers_spin.setValue(DEFAULT_WORKERS)
        self.workers_spin.setToolTip("Number of worker processes")
        self.workers_spin.setEnabled(False)
        self.parallel_check.toggled.connect(self.workers_spin.setEnabled)
        layout.addWidget(self._row(self.parallel_check, QtWidgets.QLabel("workers"), self.workers_spin))

        self.run_button = self._button("Run batch", self.start, "Process the whole sequence")
        self.stop_button = self._button("Stop", self.stop, "Stop after the current serial")
        self.stop_button.setEnabled(False)
        layout.addWidget(self._row(self.run_button, self.stop_button))
        self.progress = QtWidgets.QProgressBar()
        self.progress.setFormat("%v / %m")
        layout.addWidget(self.progress)
        self.progress_label = QtWidgets.QLabel("")
        layout.addWidget(self.progress_label)
        layout.addWidget(self._row(self._button("Open results folder", self._open_results),
                                   self._button("Open report", self._open_report)))
        self.follow_check = QtWidgets.QCheckBox("Follow the latest serial while running")
        self.follow_check.setChecked(True)
        self.follow_check.setToolTip("Show each serial's figures as soon as it is done")
        layout.addWidget(self._row(self.follow_check,
                                   self._button("Figure window", self.show_figure_window,
                                                "Subtraction, Guinier and P(r) of the selected serial")))

        messages = QtWidgets.QGroupBox("Messages")
        box = QtWidgets.QVBoxLayout(messages)
        self.messages = QtWidgets.QTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMinimumHeight(8 * self.messages.fontMetrics().lineSpacing() + 12)
        box.addWidget(self.messages)
        box.addWidget(self._button("Clear", self.messages.clear))
        layout.addWidget(messages)
        layout.addStretch(1)
        self._update_sequence_label()
        return panel

    def _build_table(self) -> QtWidgets.QWidget:
        self.table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(lambda row, *_a: self._show_row(row))
        return self.table

    def _build_figure_view(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.figure_box = QtWidgets.QComboBox()
        self.figure_box.setToolTip("Averaging figures of the selected serial (SAXS, WAXS)")
        self.figure_box.currentIndexChanged.connect(self._show_figure)
        layout.addWidget(self.figure_box)
        self.figure_label = ScaledImage("Averaging and radiation-damage figures appear here.")
        layout.addWidget(self.figure_label, 1)
        return panel

    # -- folders and options -------------------------------------------------------

    def set_root(self, root: str) -> None:
        defaults = BatchSettings.defaults(root)
        self.saxs_edit.setText(defaults.saxs_dir)
        self.waxs_edit.setText(defaults.waxs_dir)
        self.processed_edit.setText(defaults.processed_dir)

    def _on_choose_root(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Measurement folder",
                                                            self._session.start_directory())
        if folder:
            self.set_root(folder)

    def _choose_folder(self, edit: QtWidgets.QLineEdit, title: str) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, title, edit.text() or
                                                            self._session.start_directory())
        if folder:
            edit.setText(folder)

    def _on_choose_atsas(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "ATSAS bin folder",
                                                            self.atsas_edit.text() or "C:\\")
        if folder:
            self.atsas_edit.setText(folder)
            self._store(KEY_ATSAS, folder)

    def test_atsas(self) -> bool:
        ok, message = check_atsas(self.atsas_edit.text().strip())
        self._report("ATSAS", [("ok" if ok else "error", message)])
        if ok:
            self._store(KEY_ATSAS, self.atsas_edit.text().strip())
        return ok

    def _update_sequence_label(self) -> None:
        text = self.serials_edit.text()
        if not text.strip():
            self.sequence_label.setText("")
            return
        try:
            order = parse_serials(text)
        except ValueError as exc:
            self.sequence_label.setText(f"<span style='color:{MESSAGE_COLOURS['error']}'>"
                                        f"{html.escape(str(exc))}</span>")
            return
        shown = ", ".join(map(str, order[:40])) + (" …" if len(order) > 40 else "")
        self.sequence_label.setText(f"{len(order)} serial(s): {shown}")

    def settings(self) -> BatchSettings:
        params = OutlierParams(method=self.method_box.currentData(), q1=self.q1_spin.value(),
                               q2=self.q2_spin.value(), n_mad=self.nmad_spin.value(),
                               n_severe=self.severe_spin.value())
        return BatchSettings(
            saxs_dir=self.saxs_edit.text().strip(), waxs_dir=self.waxs_edit.text().strip(),
            processed_dir=self.processed_edit.text().strip(), serials=self.serials_edit.text(),
            process_waxs=self.waxs_check.isChecked(), outliers=params,
            waxs_own_outliers=self.waxs_own_check.isChecked(), check_damage=self.damage_check.isChecked(),
            guinier=self.guinier_check.isChecked(), pddf=self.pddf_check.isChecked(),
            pddf_q_max=self.pddf_qmax_spin.value(),
            atsas_bin=self.atsas_edit.text().strip(),
            report_name=self.report_edit.text().strip() or DEFAULT_REPORT,
            save_figures=self.figures_check.isChecked(),
            workers=self.workers_spin.value() if self.parallel_check.isChecked() else 1)

    # -- preview ---------------------------------------------------------------------

    def preview(self) -> list[tuple]:
        """Fill the table with what will be processed; returns the rows."""
        settings = self.settings()
        try:
            order = parse_serials(settings.serials)
        except ValueError as exc:
            self._report("Preview", [("error", str(exc))])
            return []
        saxs = index_folder(settings.saxs_dir, "S")
        waxs = index_folder(settings.waxs_dir, "W") if settings.process_waxs else {}
        rows, lines, background = [], [], ""
        for serial1 in order:
            groups = saxs.get(serial1, [])
            if not groups:
                rows.append((serial1, "(no SAXS files)", "missing", "", "", "", "error"))
                lines.append(("error", f"serial {serial1}: no SAXS files"))
                continue
            for group in groups:
                role = "background" if is_background(group.name) else "sample"
                wcount = sum(len(g.shots) for g in waxs.get(serial1, []))
                shots = f"{len(group.shots)}" + (f" / W {wcount}" if settings.process_waxs else "")
                if role == "background":
                    background = group.name
                    rows.append((serial1, group.name, role, shots, "", "", "ok"))
                else:
                    rows.append((serial1, group.name, role, shots, "", background or "(none)",
                                 "ok" if background else "warn"))
                    if not background:
                        lines.append(("warn", f"{group.name}: no background before it -- will not be subtracted"))
        self.results = []
        self.table.setRowCount(0)
        for serial1, name, role, shots, outliers, bg, level in rows:
            self._append_row([serial1, name, role, shots, outliers, bg, "", "", "", ""], level)
        n_bg = sum(1 for r in rows if r[2] == "background")
        n_sample = sum(1 for r in rows if r[2] == "sample")
        lines.insert(0, ("ok", f"{len(order)} serial(s): {n_bg} background(s), {n_sample} sample(s)"))
        self._report("Preview", lines)
        return rows

    # -- running -----------------------------------------------------------------------

    def start(self) -> bool:
        if self.worker is not None:
            return False
        settings = self.settings()
        try:
            order = parse_serials(settings.serials)
        except ValueError as exc:
            self._report("Run batch", [("error", str(exc))])
            return False
        if not os.path.isdir(settings.saxs_dir):
            self._report("Run batch", [("error", f"SAXS folder not found: {settings.saxs_dir or '(empty)'}")])
            return False
        if not settings.processed_dir:
            self._report("Run batch", [("error", "Choose a results folder.")])
            return False
        if settings.guinier or settings.pddf:
            ok, message = check_atsas(settings.atsas_bin)
            if not ok:
                self._report("Run batch", [("warn", f"ATSAS: {message} -- Guinier and P(r) are skipped")])
                settings.guinier = settings.pddf = False
        self._store(KEY_SERIALS, settings.serials)
        self._store(KEY_REPORT, settings.report_name)
        if settings.atsas_bin:
            self._store(KEY_ATSAS, settings.atsas_bin)
        self.results = []
        self.table.setRowCount(0)
        self._window_closed_by_user = False
        self.progress.setRange(0, len(order))
        self.progress.setValue(0)
        self._report("Run batch", [("ok", f"{len(order)} serial(s) → {settings.processed_dir}")])
        self.worker = BatchWorker(settings, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.serial_done.connect(self._on_serial_done)
        self.worker.run_done.connect(self._on_run_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_thread_finished)
        self.run_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.worker.start()
        return True

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.progress_label.setText("Stopping after the current serial…")

    def wait(self, msecs: int = 600000) -> bool:
        """Block until the worker ends (tests); events are then delivered."""
        if self.worker is None:
            return True
        done = self.worker.wait(msecs)
        QtWidgets.QApplication.processEvents()
        QtWidgets.QApplication.processEvents()
        return done

    def _on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setValue(done)
        self.progress_label.setText(text)

    def _on_serial_done(self, result: SerialResult) -> None:
        self.results.append(result)
        saxs, g, p = result.saxs, result.guinier, result.gnom
        level = "error" if any(lv == "error" for lv, _t in result.messages) else \
            "warn" if any(lv == "warn" for lv, _t in result.messages) else "ok"
        self._append_row([
            result.serial1, result.name, result.role or "failed",
            "" if saxs is None else f"{saxs.n_shots}" + (f" / W {result.waxs.n_shots}" if result.waxs else ""),
            "" if saxs is None else (" ".join(map(str, saxs.outliers)) or "none"),
            result.background,
            f"{g.rg:.2f} ± {g.rg_err:.2f}" if g else "",
            f"{g.i0:.3e}" if g else "",
            f"{p.dmax:.1f}" if p else "",
            result.damage.verdict.split(";")[0] if result.damage else "",
        ], level)
        self._report(f"Serial {result.serial1}: {result.name}", result.messages)
        row = self.table.rowCount() - 1
        if self.follow_check.isChecked() or self.table.currentRow() < 0:
            if self.table.currentRow() == row:
                self._show_row(row)
            else:
                self.table.selectRow(row)          # -> _show_row
        if result.role == "sample" and result.figures and not self._window_closed_by_user \
                and not self.figure_window.isVisible():
            self.show_figure_window()

    def _on_run_done(self, batch) -> None:
        self.last_run = batch
        lines = [("ok", f"{len(batch.results)} serial(s) processed" + (" (stopped)" if batch.stopped else "")
                  + (f" with {batch.workers_used} worker processes" if batch.workers_used > 1 else ""))]
        if batch.parallel_note:
            lines.append(("warn", f"Parallel run: {batch.parallel_note}"))
        elif batch.settings.workers > 1 and batch.workers_used == 1:
            lines.append(("ok", f"Ran one at a time: fewer than {PARALLEL_MIN_SERIALS_PER_WORKER} serials per "
                                "worker (starting workers would cost more than it saves)"))
        if not batch.settings.save_figures:
            lines.append(("ok", "Figures were not saved (option off)"))
        if batch.report_path:
            note = batch.report_note
            trouble = "could not" in note or "not available" in note
            lines.append(("warn" if trouble else "ok", f"Report: {note}"))
            lines.append(("ok", f"Report file: {batch.report_path}"))
        lines.append(("ok", f"Summary table: {batch.summary_path}"))
        self._report("Batch finished", lines)
        self.status_message.emit(f"Batch finished: {len(batch.results)} serial(s)")

    def _on_failed(self, message: str) -> None:
        self._report("Batch failed", [("error", message)])

    def _on_thread_finished(self) -> None:
        self.worker = None
        self.run_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.progress_label.setText("")

    # -- table and figures ---------------------------------------------------------------

    def _append_row(self, values: list, level: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate(values):
            item = QtWidgets.QTableWidgetItem(str(value))
            if level in MESSAGE_COLOURS and column in (1, 2):
                item.setForeground(QtGui.QColor(MESSAGE_COLOURS[level]))
            self.table.setItem(row, column, item)

    def _show_row(self, row: int) -> None:
        self.figure_box.blockSignals(True)
        self.figure_box.clear()
        if 0 <= row < len(self.results):
            result = self.results[row]
            for caption, path in result.figures:
                if is_embedded_figure(path):
                    self.figure_box.addItem(caption, path)
            self.figure_window.show_result(result)
        self.figure_box.blockSignals(False)
        self._show_figure()

    def _show_figure(self, _index: int = 0) -> None:
        self.figure_label.show_file(self.figure_box.currentData() or "",
                                    "No figure for this row." if self.results else "")

    def show_figure_window(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.results):
            self.figure_window.show_result(self.results[row])
        self.figure_window.show()
        self.figure_window.raise_()

    def figure_window_closed(self) -> None:
        self._window_closed_by_user = True

    def _open_results(self) -> None:
        folder = self.processed_edit.text().strip()
        if os.path.isdir(folder):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    def _open_report(self) -> None:
        path = self.last_run.report_path if self.last_run else ""
        if path and os.path.isfile(path):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
        else:
            self._report("Open report", [("warn", "No report from this session yet.")])

    def _report(self, title: str, lines: list[tuple[str, str]]) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        parts = [f"<b>{stamp} — {html.escape(title)}</b>"]
        for level, text in lines:
            colour = MESSAGE_COLOURS.get(level)
            text = html.escape(text)
            parts.append(f"<span style='color:{colour}'>{text}</span>" if colour else text)
        self.messages.append("<br>".join(parts))
        bar = self.messages.verticalScrollBar()
        bar.setValue(bar.maximum())
