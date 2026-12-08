"""The Background Subtraction tab -- background subtraction of averaged 1-D data (Phase 5).

Up to 20 sample/background pairs, each with its own alpha and beta::

    I_sub = I_sample - alpha * I_background - beta

* **Load samples…** fills rows from a multi-file choice; **Background for
  all…** sets one background for every row (one buffer, many samples).
* Ticked rows are plotted: sample (solid), background (dashed), subtracted
  (thick), each row in its own colour.  With exactly one row active,
  *α·background* shows the scaled background -- exactly what is subtracted --
  against the sample.
* alpha and beta are typed per row; the slider adjusts the selected row's
  alpha finely (0.8–1.2) with the plot following live.
* **Save subtracted** writes ``<sample>_bsub.dat`` for every ticked row, by
  default beside its sample file, with the parent files, alpha and beta in
  the header.

The maths is in :mod:`pysaxsproc.oned.subtract`.
"""

from __future__ import annotations

import datetime
import html
import os
from dataclasses import dataclass

from ..model.session import Session
from ..viewer.qtcompat import QtCore, QtWidgets
from ..viewer.typed_spin import TypedDoubleSpinBox
from .curves import Curve, read_curve
from .panel import PLOT_STYLES, CurvePlot
from .subtract import bsub_path, scaled_background, subtract, write_bsub

MAX_PAIRS = 20
COL_USE, COL_SAMPLE, COL_BACKGROUND, COL_ALPHA, COL_BETA = range(5)

#: The alpha slider: 0.8 to 1.2 in steps of 0.0001.
SLIDER_MIN, SLIDER_MAX, SLIDER_STEP = 0.8, 1.2, 0.0001
#: Values labelled under the slider (with tick marks).
SLIDER_LABELS = (0.8, 0.9, 1.0, 1.1, 1.2)


class SliderScale(QtWidgets.QWidget):
    """Labels drawn under a horizontal slider exactly where the handle's
    centre is for each value.

    Labels in a plain row of QLabels only line up by luck: the slider's usable
    groove is shorter than the widget by the handle's width, and the style
    decides the margins.  Here the positions come from the style itself
    (``QStyle.sliderPositionFromValue`` over the handle's travel).
    """

    def __init__(self, slider: QtWidgets.QSlider, labels: list[tuple[int, str]], parent=None) -> None:
        super().__init__(parent)
        self.slider = slider
        self.labels = labels
        self.setMinimumHeight(self.fontMetrics().height() + 2)

    @staticmethod
    def style_option(slider: QtWidgets.QSlider) -> QtWidgets.QStyleOptionSlider:
        """The slider's style option, filled in here: ``QSlider.initStyleOption``
        is protected, and calling it from outside crashes PyQt6 on Windows."""
        option = QtWidgets.QStyleOptionSlider()
        option.initFrom(slider)
        option.subControls = QtWidgets.QStyle.SubControl.SC_None
        option.activeSubControls = QtWidgets.QStyle.SubControl.SC_None
        option.orientation = slider.orientation()
        option.minimum = slider.minimum()
        option.maximum = slider.maximum()
        option.tickPosition = slider.tickPosition()
        option.tickInterval = slider.tickInterval()
        option.upsideDown = slider.invertedAppearance() != (
            slider.orientation() == QtCore.Qt.Orientation.Vertical)
        option.direction = slider.layoutDirection()
        option.sliderPosition = slider.sliderPosition()
        option.sliderValue = slider.value()
        option.singleStep = slider.singleStep()
        option.pageStep = slider.pageStep()
        return option

    def label_positions(self) -> list[tuple[float, str]]:
        """(x centre in this widget's coordinates, text) for each label."""
        option = self.style_option(self.slider)
        style = self.slider.style()
        groove = style.subControlRect(QtWidgets.QStyle.ComplexControl.CC_Slider, option,
                                      QtWidgets.QStyle.SubControl.SC_SliderGroove, self.slider)
        handle = style.subControlRect(QtWidgets.QStyle.ComplexControl.CC_Slider, option,
                                      QtWidgets.QStyle.SubControl.SC_SliderHandle, self.slider)
        travel = groove.width() - handle.width()
        # The slider's left edge in this widget's coordinates (siblings, so
        # through screen coordinates -- mapTo() needs an ancestor).
        offset = self.slider.mapToGlobal(QtCore.QPoint(0, 0)).x() - self.mapToGlobal(QtCore.QPoint(0, 0)).x()
        positions = []
        for value, text in self.labels:
            pixel = QtWidgets.QStyle.sliderPositionFromValue(self.slider.minimum(), self.slider.maximum(),
                                                             value, travel, option.upsideDown)
            positions.append((offset + groove.x() + pixel + handle.width() / 2, text))
        return positions

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt override
        from ..viewer.qtcompat import QtGui

        painter = QtGui.QPainter(self)
        metrics = self.fontMetrics()
        for x, text in self.label_positions():
            width = metrics.horizontalAdvance(text)
            left = int(round(x - width / 2))
            left = max(0, min(left, self.width() - width))      # keep the end labels inside
            painter.drawText(left, metrics.ascent() + 1, text)
        painter.end()

MESSAGE_COLOURS = {"warn": "#c86400", "error": "#c8281e"}


@dataclass
class Pair:
    sample: str = ""
    background: str = ""


class SubtractPanel(QtWidgets.QWidget):
    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self.pairs = [Pair() for _ in range(MAX_PAIRS)]
        self._cache: dict[str, Curve | None] = {}
        self._updating = False
        self.plotted: dict[str, Curve] = {}
        self._last_dir = ""

        self.plot = CurvePlot()
        self.plot.curve_picked.connect(self._on_curve_picked)
        self.plot.curve_remove_requested.connect(self._on_curve_remove)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        table_panel = self._build_table()
        table_panel.setMinimumWidth(300)
        splitter.addWidget(table_panel)
        self.plot.setMinimumWidth(480)
        splitter.addWidget(self.plot)
        controls = self._build_controls()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(min(controls.sizeHint().width() + 24, 320))
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([420, 760, 320])
        splitter.setCollapsible(1, False)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        self._update_selected_row()

    # -- construction ------------------------------------------------------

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

    def _build_table(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(QtWidgets.QLabel(
            f"Sample / background pairs (up to {MAX_PAIRS}):  I_sub = I_sample − α·I_bg − β"))
        self.table = QtWidgets.QTableWidget(MAX_PAIRS, 5)
        self.table.setHorizontalHeaderLabels(["Use", "Sample", "Background", "α", "β"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_SAMPLE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_BACKGROUND, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.alpha_spins: list[TypedDoubleSpinBox] = []
        self.beta_spins: list[TypedDoubleSpinBox] = []
        for row in range(MAX_PAIRS):
            use = QtWidgets.QTableWidgetItem()
            use.setFlags(QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsEnabled
                         | QtCore.Qt.ItemFlag.ItemIsSelectable)
            use.setCheckState(QtCore.Qt.CheckState.Unchecked)
            self.table.setItem(row, COL_USE, use)
            for column in (COL_SAMPLE, COL_BACKGROUND):
                self.table.setItem(row, column, QtWidgets.QTableWidgetItem(""))
            alpha = self._spin(1.0, 6, "α: scale of the background")
            beta = self._spin(0.0, 6, "β: constant subtracted as well")
            self.table.setCellWidget(row, COL_ALPHA, alpha)
            self.table.setCellWidget(row, COL_BETA, beta)
            self.alpha_spins.append(alpha)
            self.beta_spins.append(beta)
        self.table.setColumnWidth(COL_USE, 38)
        self.table.setColumnWidth(COL_ALPHA, 82)
        self.table.setColumnWidth(COL_BETA, 82)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.currentCellChanged.connect(lambda *_a: self._update_selected_row())
        layout.addWidget(self.table, 1)
        layout.addWidget(self._row(
            self._button("Load samples…", self._on_load_samples,
                         "Choose sample files; they fill the empty rows in order"),
            self._button("Background for all…", self._on_background_for_all,
                         "One background file for every row that has a sample"),
        ))
        layout.addWidget(self._row(
            self._button("Sample for row…", self._on_sample_for_row, "Set the selected row's sample"),
            self._button("Background for row…", self._on_background_for_row,
                         "Set the selected row's background"),
        ))
        layout.addWidget(self._row(
            self._button("Clear row", self._on_clear_row),
            self._button("Clear all", self.clear_all),
        ))
        return panel

    def _spin(self, value: float, decimals: int, tooltip: str) -> TypedDoubleSpinBox:
        spin = TypedDoubleSpinBox()
        spin.setRange(-1e9, 1e9)
        spin.setDecimals(decimals)
        spin.setValue(value)
        spin.setKeyboardTracking(False)
        spin.setToolTip(tooltip)
        spin.valueChanged.connect(self._on_parameter_changed)
        return spin

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        plot_group = QtWidgets.QGroupBox("Plot")
        form = QtWidgets.QFormLayout(plot_group)
        self._style_box = QtWidgets.QComboBox()
        self._style_box.addItems(PLOT_STYLES)
        self._style_box.currentTextChanged.connect(lambda _t: self.redraw())
        form.addRow("Style", self._style_box)
        self._show_sample = QtWidgets.QCheckBox("Sample")
        self._show_background = QtWidgets.QCheckBox("Background")
        self._show_subtracted = QtWidgets.QCheckBox("Subtracted")
        self._show_scaled = QtWidgets.QCheckBox("α·background")
        self._show_scaled.setToolTip(
            "With exactly one pair in use: the background times α (plus β) -- what is "
            "subtracted -- to compare with the sample")
        self._error_check = QtWidgets.QCheckBox("Error bars")
        self._legend_check = QtWidgets.QCheckBox("Legend")
        for box, on in ((self._show_sample, True), (self._show_background, True),
                        (self._show_subtracted, True), (self._show_scaled, False),
                        (self._error_check, False), (self._legend_check, True)):
            box.setChecked(on)
            box.toggled.connect(lambda _on: self.redraw())
        form.addRow(self._row(self._show_sample, self._show_background))
        form.addRow(self._row(self._show_subtracted, self._show_scaled))
        form.addRow(self._row(self._error_check, self._legend_check))
        layout.addWidget(plot_group)

        adjust_group = QtWidgets.QGroupBox("Adjust α (selected row)")
        adjust = QtWidgets.QVBoxLayout(adjust_group)
        self._row_label = QtWidgets.QLabel("")
        self._row_label.setWordWrap(True)
        adjust.addWidget(self._row_label)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(0, round((SLIDER_MAX - SLIDER_MIN) / SLIDER_STEP))
        self.slider.setToolTip(f"Fine α, {SLIDER_MIN}–{SLIDER_MAX}; the plot follows")
        self.slider.valueChanged.connect(self._on_slider)
        # Tick marks at the labelled values; the labels are drawn exactly under them.
        self.slider.setTickPosition(QtWidgets.QSlider.TickPosition.TicksBelow)
        self.slider.setTickInterval(round(0.1 / SLIDER_STEP))
        adjust.addWidget(self.slider)
        self.slider_scale = SliderScale(self.slider, [
            (round((value - SLIDER_MIN) / SLIDER_STEP), f"{value:.1f}") for value in SLIDER_LABELS])
        adjust.addWidget(self.slider_scale)
        adjust.addWidget(self._button("Use this α and β for all rows", self.copy_parameters_to_all))
        layout.addWidget(adjust_group)

        save_group = QtWidgets.QGroupBox("Save")
        save = QtWidgets.QVBoxLayout(save_group)
        self._folder_edit = QtWidgets.QLineEdit()
        self._folder_edit.setPlaceholderText("beside each sample file")
        self._folder_edit.setToolTip("Where <sample>_bsub.dat files are written; empty = "
                                     "the sample's own folder")
        save.addWidget(QtWidgets.QLabel("Output folder"))
        save.addWidget(self._row(self._folder_edit, self._button("…", self._on_choose_folder)))
        save.addWidget(self._button("Save subtracted (rows in use)", self.save_all,
                                    "Write <sample>_bsub.dat for every ticked row"))
        layout.addWidget(save_group)

        messages_group = QtWidgets.QGroupBox("Messages")
        messages = QtWidgets.QVBoxLayout(messages_group)
        self.messages = QtWidgets.QTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMinimumHeight(6 * self.messages.fontMetrics().lineSpacing() + 12)
        messages.addWidget(self.messages)
        messages.addWidget(self._button("Clear", self.messages.clear))
        layout.addWidget(messages_group)
        layout.addStretch(1)
        return panel

    # -- pairs -------------------------------------------------------------

    def _start_dir(self) -> str:
        return self._last_dir or self._session.start_directory()

    def _ask_files(self, title: str, multiple: bool) -> list[str]:
        filters = "1-D data (*.dat *.avg *.txt *.csv *.chi *.xy);;All files (*)"
        if multiple:
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, title, self._start_dir(), filters)
        else:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, title, self._start_dir(), filters)
            paths = [path] if path else []
        if paths:
            self._last_dir = os.path.dirname(paths[0])
        return paths

    def set_pair(self, row: int, sample: str | None = None, background: str | None = None,
                 use: bool | None = None) -> None:
        """Set a row's files (None = leave as is); a row with a sample is ticked."""
        pair = self.pairs[row]
        if sample is not None:
            pair.sample = sample
        if background is not None:
            pair.background = background
        self._updating = True
        try:
            for column, path in ((COL_SAMPLE, pair.sample), (COL_BACKGROUND, pair.background)):
                item = self.table.item(row, column)
                item.setText(os.path.basename(path))
                item.setToolTip(path)
            if use is None:
                use = bool(pair.sample)
            self.table.item(row, COL_USE).setCheckState(
                QtCore.Qt.CheckState.Checked if use else QtCore.Qt.CheckState.Unchecked)
        finally:
            self._updating = False
        self._update_selected_row()
        self.redraw()

    def load_samples(self, paths: list[str]) -> int:
        """Fill empty rows with ``paths`` in order; returns how many were placed."""
        placed = 0
        free = [row for row, pair in enumerate(self.pairs) if not pair.sample]
        for row, path in zip(free, paths):
            self.set_pair(row, sample=path)
            placed += 1
        if placed < len(paths):
            self._report("Load samples", [("warn", f"Only {MAX_PAIRS} pairs: "
                                                   f"{len(paths) - placed} file(s) not loaded")])
        return placed

    def set_background_for_all(self, path: str) -> None:
        for row, pair in enumerate(self.pairs):
            if pair.sample:
                self.set_pair(row, background=path, use=self._is_ticked(row))

    def _on_load_samples(self) -> None:
        paths = self._ask_files("Sample files", multiple=True)
        if paths:
            self.load_samples(paths)

    def _on_background_for_all(self) -> None:
        paths = self._ask_files("Background file (for every sample)", multiple=False)
        if paths:
            self.set_background_for_all(paths[0])

    def _selected_row(self) -> int:
        row = self.table.currentRow()
        return row if row >= 0 else 0

    def _on_sample_for_row(self) -> None:
        paths = self._ask_files("Sample file", multiple=False)
        if paths:
            self.set_pair(self._selected_row(), sample=paths[0])

    def _on_background_for_row(self) -> None:
        paths = self._ask_files("Background file", multiple=False)
        if paths:
            row = self._selected_row()
            self.set_pair(row, background=paths[0], use=self._is_ticked(row) or bool(self.pairs[row].sample))

    def _on_clear_row(self) -> None:
        self.clear_row(self._selected_row())

    def clear_row(self, row: int) -> None:
        self.pairs[row] = Pair()
        self.alpha_spins[row].setValue(1.0)
        self.beta_spins[row].setValue(0.0)
        self.set_pair(row, "", "", use=False)

    def clear_all(self) -> None:
        for row in range(MAX_PAIRS):
            self.clear_row(row)

    def _is_ticked(self, row: int) -> bool:
        return self.table.item(row, COL_USE).checkState() == QtCore.Qt.CheckState.Checked

    def active_rows(self) -> list[int]:
        """Rows that are ticked and have both a sample and a background."""
        return [row for row, pair in enumerate(self.pairs)
                if self._is_ticked(row) and pair.sample and pair.background]

    def alpha(self, row: int) -> float:
        return self.alpha_spins[row].value()

    def beta(self, row: int) -> float:
        return self.beta_spins[row].value()

    def _on_item_changed(self, item) -> None:
        if not self._updating and item.column() == COL_USE:
            self.redraw()

    def _on_parameter_changed(self, _value=None) -> None:
        if self._updating:
            return
        self._sync_slider()
        self.redraw()

    # -- alpha slider ---------------------------------------------------------

    def _update_selected_row(self) -> None:
        row = self._selected_row()
        pair = self.pairs[row]
        name = os.path.basename(pair.sample) or "(no sample)"
        self._row_label.setText(f"Row {row + 1}: {name}")
        self._sync_slider()

    def _sync_slider(self) -> None:
        value = self.alpha(self._selected_row())
        position = round((min(max(value, SLIDER_MIN), SLIDER_MAX) - SLIDER_MIN) / SLIDER_STEP)
        self.slider.blockSignals(True)
        self.slider.setValue(position)
        self.slider.blockSignals(False)

    def _on_slider(self, position: int) -> None:
        self.alpha_spins[self._selected_row()].setValue(
            round(SLIDER_MIN + position * SLIDER_STEP, 6))

    def copy_parameters_to_all(self) -> None:
        row = self._selected_row()
        alpha, beta = self.alpha(row), self.beta(row)
        self._updating = True
        try:
            for other in range(MAX_PAIRS):
                self.alpha_spins[other].setValue(alpha)
                self.beta_spins[other].setValue(beta)
        finally:
            self._updating = False
        self.redraw()

    # -- data ------------------------------------------------------------------

    def _curve(self, path: str) -> Curve | None:
        if not path:
            return None
        if path not in self._cache:
            try:
                self._cache[path] = read_curve(path)
            except (OSError, ValueError):
                self._cache[path] = None
        return self._cache[path]

    def result(self, row: int) -> Curve:
        """The subtracted curve of a row (raises ValueError with a reason)."""
        pair = self.pairs[row]
        sample, background = self._curve(pair.sample), self._curve(pair.background)
        if sample is None:
            raise ValueError(f"cannot read sample {pair.sample}")
        if background is None:
            raise ValueError(f"cannot read background {pair.background}")
        return subtract(sample, background, self.alpha(row), self.beta(row))

    # -- plotting ----------------------------------------------------------------

    def redraw(self) -> None:
        items, problems = [], []
        rows = self.active_rows()
        single = len(rows) == 1
        self._show_scaled.setEnabled(single)
        for row in rows:
            colour = f"C{row % 10}"
            tag = f"[{row + 1}] "
            pair = self.pairs[row]
            sample, background = self._curve(pair.sample), self._curve(pair.background)
            if sample is None or background is None:
                problems.append(f"row {row + 1}: cannot read "
                                f"{pair.sample if sample is None else pair.background}")
                continue
            if self._show_sample.isChecked():
                items.append((tag + sample.name, sample, colour, "sample"))
            if self._show_background.isChecked():
                items.append((tag + background.name + " (bg)", background, colour, "background"))
            if single and self._show_scaled.isChecked():
                scaled = scaled_background(sample, background, self.alpha(row), self.beta(row))
                items.append((tag + scaled.name, scaled, colour, "scaled_bg"))
            if self._show_subtracted.isChecked():
                try:
                    result = self.result(row)
                except ValueError as exc:
                    problems.append(f"row {row + 1}: {exc}")
                else:
                    items.append((tag + result.name, result, colour, "subtracted"))
        self.plotted = {label: curve for label, curve, _c, _k in items}
        self.plot.draw(items, self._style_box.currentText(), self._error_check.isChecked(),
                       self._legend_check.isChecked(), None)
        if problems:
            self.status_message.emit("; ".join(problems))

    def _row_of_label(self, label: str) -> int | None:
        if label.startswith("[") and "]" in label:
            try:
                return int(label[1:label.index("]")]) - 1
            except ValueError:
                return None
        return None

    def _on_curve_picked(self, label: str) -> None:
        row = self._row_of_label(label)
        if row is not None:
            self.table.selectRow(row)
            self.status_message.emit(f"Row {row + 1}: {label}")

    def _on_curve_remove(self, label: str) -> None:
        """Right-click a curve: take its row out of use (files are kept)."""
        row = self._row_of_label(label)
        if row is not None:
            self.table.item(row, COL_USE).setCheckState(QtCore.Qt.CheckState.Unchecked)
            self.status_message.emit(f"Row {row + 1} taken out of use")

    # -- saving -------------------------------------------------------------------

    def _on_choose_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Output folder for _bsub files", self._folder_edit.text() or self._start_dir())
        if folder:
            self._folder_edit.setText(folder)

    def save_all(self) -> list[str]:
        rows = self.active_rows()
        if not rows:
            self._report("Save subtracted", [("warn", "No row in use with both a sample and "
                                                      "a background.")])
            return []
        written, lines = [], []
        folder = self._folder_edit.text().strip()
        for row in rows:
            pair = self.pairs[row]
            try:
                result = self.result(row)
            except ValueError as exc:
                lines.append(("error", f"row {row + 1}: {exc}"))
                continue
            path = bsub_path(pair.sample, folder)
            try:
                write_bsub(path, result, pair.sample, pair.background, self.alpha(row), self.beta(row))
            except OSError as exc:
                lines.append(("error", f"row {row + 1}: cannot write {path}: {exc}"))
                continue
            written.append(path)
            lines.append(("ok", f"row {row + 1}: {os.path.basename(path)}  "
                                f"(α = {self.alpha(row):.5f}, β = {self.beta(row):.5g})"))
        if written:
            lines.append(("ok", "Written to " + ", ".join(sorted({os.path.dirname(p) for p in written}))))
        self._report("Save subtracted", lines)
        self.status_message.emit(f"Saved {len(written)} subtracted curve(s)")
        return written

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
