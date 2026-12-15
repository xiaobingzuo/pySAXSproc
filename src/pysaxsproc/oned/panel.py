"""The 1D Process tab -- averaging repeated shots and merging SAXS with WAXS.

Python counterpart of SAXSLee's 1-D workflow and of SWAXSmerge:

1. **Open Log…** reads the measurement Log file (or **Open data folder…**
   lists the ``.dat`` files of a folder when there is no Log).  Shots are
   grouped into measurements: ``S<sample>_<serial1>`` with its repeated shots
   ``_<serial2>`` underneath.
2. Tick shots to plot them -- each shot in its own colour, its SAXS curve
   and WAXS twin sharing it.  **Untick a shot to remove it** (an outlier) from the
   plot and from the average -- or **right-click its curve**.  Left-clicking a
   curve names it and selects its shot in the list.
3. **Average ticked shots** averages each measurement's ticked shots, SAXS
   and WAXS separately, and writes ``<key>.avg`` / ``W<...>.avg`` to the
   Processed folder.
4. **Merge** fits ``alpha * I_WAXS - beta = I_SAXS`` over q1–q2 and writes
   ``SW<...>.dat`` to the merged folder -- for every ticked measurement
   (using the average of its ticked shots), or for any two plotted curves.

All maths is in :mod:`pysaxsproc.oned.curves` / ``.merge`` / ``.logfile``.
"""

from __future__ import annotations

import os
import time

import numpy as np

from ..conversion.metadata import parse_meta_file
from ..model.session import Session
from ..viewer.qtcompat import Figure, FigureCanvasQTAgg, NavigationToolbar2QT, QtCore, QtWidgets
from ..viewer.typed_spin import TypedDoubleSpinBox
from .curves import Curve, average_curves, mean_metadata, read_curve, write_average
from .logfile import (
    DataFolders,
    files_in_folder,
    strip_data_extension,
    group_measurements,
    parse_log,
    parse_name,
    stems_in_folder,
)
from .merge import (
    MergeError,
    append_merge_log,
    build_merged,
    default_q_range,
    fit_merge,
    merged_name,
    write_merged,
)

PLOT_STYLES = ("logxy", "logx", "logy", "linear")

#: Selected rows in a darker grey than the platform's faint default.
SELECTION_STYLE = ("QListWidget::item:selected { background: #505050; color: white; }"
                   "QListWidget::item:selected:!active { background: #505050; color: white; }")


def pair_saxs_waxs(labels: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Pair each ``S…`` label with its ``W…`` twin; return (pairs, unpaired)."""
    present = set(labels)
    pairs, used = [], set()
    for label in labels:
        twin = "W" + label[1:]
        if label[:1] == "S" and twin in present and label not in used:
            pairs.append((label, twin))
            used.update((label, twin))
    return pairs, [label for label in labels if label not in used]
ROLE_STEM = QtCore.Qt.ItemDataRole.UserRole
ROLE_KEY = QtCore.Qt.ItemDataRole.UserRole + 1


#: How close (screen pixels) a click must be to a curve to pick it.
PICK_DISTANCE_PX = 8
#: While plotting takes longer than this (s), the window is kept responsive --
#: events are processed between curves, so Stop plotting and the tick boxes work.
PLOT_EVENTS_INTERVAL_S = 0.15
#: Auto-update of the measurement list (a Log file still being written), s.
AUTO_UPDATE_INTERVAL_S = 10

#: Longest legend; beyond it the last entry reads "... and N more".
LEGEND_MAX_ENTRIES = 40


def nearest_line(lines: dict, x: float, y: float, max_distance: float = PICK_DISTANCE_PX):
    """Label of the curve nearest to screen point (x, y), or "" if none is close.

    Distance is measured to the curve's line *segments* in display (pixel)
    coordinates, so it is the same on linear and log axes and favours the
    curve actually under the pointer when several overlap.
    """
    best_label, best = "", float(max_distance)
    point = np.array([x, y])
    for label, line in lines.items():
        if not line.get_visible():
            continue
        xy = line.get_xydata()
        xy = xy[np.all(np.isfinite(xy), axis=1)]
        if len(xy) == 0:
            continue
        try:
            pts = line.axes.transData.transform(xy)
        except ValueError:          # e.g. non-positive data on a log axis
            continue
        pts = pts[np.all(np.isfinite(pts), axis=1)]
        if len(pts) == 0:
            continue
        if len(pts) == 1:
            distance = np.hypot(*(pts[0] - point))
        else:
            a, b = pts[:-1], pts[1:]
            ab = b - a
            length2 = np.einsum("ij,ij->i", ab, ab)
            t = np.clip(np.einsum("ij,ij->i", point - a, ab) / np.where(length2 > 0, length2, 1), 0, 1)
            closest = a + ab * t[:, None]
            distance = np.min(np.hypot(*(closest - point).T))
        # "<=": on a tie the curve drawn later -- on top, the one the user
        # sees -- wins.  Averages and merged curves are drawn after their
        # shots and often lie right on them.
        if distance <= best:
            best_label, best = label, distance
    return best_label


class CurvePlot(QtWidgets.QWidget):
    """Matplotlib plot of 1-D curves.

    Left click near a curve emits ``curve_picked`` (identify it); right click
    emits ``curve_remove_requested`` (take it off the plot).  Clicks are
    ignored while the toolbar's zoom or pan mode owns the mouse.
    """

    curve_picked = QtCore.pyqtSignal(str)
    curve_remove_requested = QtCore.pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.figure = Figure(figsize=(7, 5), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.axes = self.figure.add_subplot(111)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.lines: dict[str, object] = {}
        self.legend = None
        self.q_lines: list = []
        # The limits matplotlib chose last time, and for which plot style: a
        # view that differs from them was set by the user (zoom / pan).
        self._auto_view = None
        self._style = None

    def _on_press(self, event) -> None:
        if getattr(self.toolbar, "mode", "") or event.inaxes is not self.axes:
            return
        if self.legend is not None and self.legend.contains(event)[0]:
            return                      # a click on the legend drags it, nothing else
        label = nearest_line(self.lines, event.x, event.y)
        if not label:
            return
        if event.button == 3:
            self.curve_remove_requested.emit(label)
        elif event.button == 1:
            self.curve_picked.emit(label)

    def draw(self, items, style: str, error_bars: bool, legend: bool,
             q_lines: tuple[float, float] | None, highlight: str = "", checkpoint=None) -> int:
        """``items`` = (label, Curve, colour, kind) with kind shot/avg/merged/extra.

        ``checkpoint(i, n)`` is called before each curve; when it returns True
        no more curves are added (Stop plotting) and the axes are finished with
        what is there.  Returns the number of curves drawn.

        A zoomed-in view survives the redraw (checking a merge means looking at
        the overlap region, and re-zooming after every change was the
        complaint).  Only a change of plot style -- where old limits may be
        meaningless, e.g. negative on a log axis -- or the toolbar's Home
        brings back the full view.
        """
        ax = self.axes
        kept_view = None
        if self._auto_view is not None and style == self._style and self.lines:
            current = (ax.get_xlim(), ax.get_ylim())
            if current != self._auto_view:
                kept_view = current
        ax.clear()
        self.lines.clear()
        self.legend = None
        # "merged" (from an average) is black; "merged_shot" keeps its shot's
        # colour, so several individually merged shots stay distinguishable.
        # The last four kinds are the Background Subtraction tab's.
        widths = {"shot": 1.0, "avg": 2.4, "merged": 2.6, "merged_shot": 2.2, "extra": 1.4,
                  "sample": 1.2, "background": 1.2, "subtracted": 2.4, "scaled_bg": 1.8}
        linestyles = {"extra": "--", "background": "--", "scaled_bg": ":"}
        for number, (label, curve, colour, kind) in enumerate(items):
            if checkpoint is not None and checkpoint(number, len(items)):
                break
            width = widths[kind] + (1.5 if label == highlight else 0.0)
            linestyle = linestyles.get(kind, "-")
            if kind == "merged":
                colour = "black"
            if error_bars:
                container = ax.errorbar(curve.q, curve.intensity, yerr=curve.error,
                                        color=colour, linewidth=width, linestyle=linestyle,
                                        elinewidth=0.6, label=label)
                line = container.lines[0]
            else:
                (line,) = ax.plot(curve.q, curve.intensity, color=colour, linewidth=width,
                                  linestyle=linestyle, label=label)
            self.lines[label] = line
        ax.set_xscale("log" if style in ("logxy", "logx") else "linear")
        ax.set_yscale("log" if style in ("logxy", "logy") else "linear")
        ax.set_xlabel("q (Å⁻¹)")
        ax.set_ylabel("I(q)")
        ax.grid(True, which="both", alpha=0.25)
        q1, q2 = q_lines if q_lines is not None else (1.0, 1.0)
        self.q_lines = [ax.axvline(q1, color="red", linewidth=1.5, label="_q1"),
                        ax.axvline(q2, color="blue", linewidth=1.5, label="_q2")]
        for line in self.q_lines:
            line.set_visible(q_lines is not None)
        # The full view, as autoscaling sees it -- excluding the q lines, which
        # must not stretch the axes to q = 1 when hidden.
        ax.relim(visible_only=True)
        ax.autoscale_view()
        self._auto_view = (ax.get_xlim(), ax.get_ylim())
        self._style = style
        # Make the full view the toolbar's Home, then restore the user's zoom
        # on top of it (so Back/Home still lead out of it).
        self.toolbar.update()
        self.toolbar.push_current()
        if kept_view is not None:
            ax.set_xlim(kept_view[0])
            ax.set_ylim(kept_view[1])
            self.toolbar.push_current()
        if legend and items:
            # One entry per shot: a WAXS twin shares its SAXS curve's colour,
            # so listing both only doubled the legend.  Very long lists are
            # cut, with a final "... and N more" entry.
            entries = [(label, line) for label, line in self.lines.items()
                       if not (label[:1] == "W" and "S" + label[1:] in self.lines)]
            if len(entries) > LEGEND_MAX_ENTRIES:
                hidden = len(entries) - (LEGEND_MAX_ENTRIES - 1)
                entries = entries[:LEGEND_MAX_ENTRIES - 1]
                (dummy,) = ax.plot([], [], linestyle="none", label=f"... and {hidden} more")
                entries.append((dummy.get_label(), dummy))
            columns = 1 if len(entries) <= 12 else (2 if len(entries) <= 26 else 3)
            self.legend = ax.legend([line for _, line in entries], [label for label, _ in entries],
                                    fontsize=7, loc="upper right", ncols=columns, framealpha=0.8)
            # Not part of the layout: with "constrained" layout a legend inside
            # the axes still counts towards the axes' size, so a long legend
            # squeezed the plot vertically.  It may now overlap the curves
            # instead -- drag it out of the way.
            self.legend.set_in_layout(False)
            self.legend.set_draggable(True)
        self.canvas.draw_idle()
        return len(self.lines)

    def set_q_lines(self, q1: float, q2: float, visible: bool) -> None:
        """Move or show/hide the q1/q2 lines without touching the view."""
        if len(self.q_lines) != 2:
            return
        for line, q in zip(self.q_lines, (q1, q2)):
            line.set_xdata([q, q])
            line.set_visible(visible)
        self.canvas.draw_idle()


class OneDPanel(QtWidgets.QWidget):
    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self.folders: DataFolders | None = None
        self.source = ""
        self.measurements = []
        self.dates: dict[str, str] = {}
        self._cache: dict[str, Curve | None] = {}
        self.averages: dict[str, tuple[Curve | None, Curve | None]] = {}
        self.merged: dict[str, Curve] = {}
        self.merged_shots: dict[str, Curve] = {}
        self.extras: list[Curve] = []
        self.plotted: dict[str, Curve] = {}
        self._picked = ""
        self._updating = False
        self._last_merge_error = ""
        # Interruptible plotting: see redraw().
        self._plotting = False
        self._stop_plot = False
        self._replot = False
        self._plot_started = 0.0
        self._last_events = 0.0
        self.plot_stopped = False          # the last plot was cut short by Stop plotting
        #: What the list was read from, for Update list: ("log", path),
        #: ("folder", folder) or ("root", measurement folder).
        self._source_kind: tuple[str, str] | None = None
        # Tick changes are collected and drawn once: ticking a measurement makes
        # Qt tick each of its shots, one itemChanged per shot -- redrawing after
        # every one plotted 1, 2, 3 ... 1000 curves (~500 000 curve draws).
        self._redraw_timer = QtCore.QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(0)
        self._redraw_timer.timeout.connect(self.redraw)
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setInterval(AUTO_UPDATE_INTERVAL_S * 1000)
        self._auto_timer.timeout.connect(lambda: self.update_list(quiet=True))

        self.plot = CurvePlot()
        self.plot.curve_picked.connect(self._on_curve_picked)
        self.plot.curve_remove_requested.connect(self.remove_curve)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_list())
        splitter.addWidget(self.plot)
        controls = self._build_controls()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(controls.sizeHint().width() + 24)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([280, 760, 320])
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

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

    def _number(self, value: float, decimals: int, tooltip: str = "") -> TypedDoubleSpinBox:
        spin = TypedDoubleSpinBox()
        spin.setRange(-1e9, 1e9)
        spin.setDecimals(decimals)
        spin.setValue(value)
        spin.setKeyboardTracking(False)
        if tooltip:
            spin.setToolTip(tooltip)
        return spin

    def _build_list(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self._row(
            self._button("Open Log…", self._on_open_log, "Read the measurement Log file (#Z lines)"),
            self._button("Open data folder…", self._on_open_folder,
                         "List every 1-D file (.dat, .avg, .txt ...) of any folder -- e.g. "
                         "Processed, to merge averaged SAXS and WAXS. A measurement folder "
                         "holding SAXS/Averaged works too."),
        ))
        self._update_button = self._button(
            "Update list", self.update_list,
            "Read the Log file (or folder) again and add new measurements and shots -- "
            "ticks, averages and merges are kept")
        self._update_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_BrowserReload))
        self._update_button.setEnabled(False)
        self._auto_update_check = QtWidgets.QCheckBox(f"Auto-update ({AUTO_UPDATE_INTERVAL_S} s)")
        self._auto_update_check.setToolTip("Update the list every "
                                           f"{AUTO_UPDATE_INTERVAL_S} s while a measurement is running")
        self._auto_update_check.setEnabled(False)
        self._auto_update_check.toggled.connect(self._on_auto_update)
        layout.addWidget(self._row(self._update_button, self._auto_update_check))
        self._source_label = QtWidgets.QLabel("No Log file loaded.")
        self._source_label.setWordWrap(True)
        layout.addWidget(self._source_label)
        self._filter_edit = QtWidgets.QLineEdit()
        self._filter_edit.setPlaceholderText("Filter: words separated by spaces")
        self._filter_edit.setToolTip("Show only measurements whose name contains every word")
        self._filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self._filter_edit)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Measurement / shot", "Date"])
        self.tree.setColumnWidth(0, 200)
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self._row(
            self._button("All", lambda: self._check_all(True), "Tick every shown measurement"),
            self._button("None", lambda: self._check_all(False), "Untick everything"),
            self._button("Expand", self.tree.expandAll),
            self._button("Collapse", self.tree.collapseAll),
        ))
        self._untick_button = self._button(
            "Untick picked", self.untick_picked,
            "Remove the curve last clicked in the plot (an outlier) from the plot and the average")
        self._untick_button.setEnabled(False)
        layout.addWidget(self._untick_button)
        self._count_label = QtWidgets.QLabel("")
        layout.addWidget(self._count_label)
        self._plot_progress = QtWidgets.QLabel("")
        layout.addWidget(self._plot_progress)
        self.stop_plot_button = self._button(
            "Stop plotting", self.stop_plotting,
            "Stop reading and drawing curves -- what is drawn so far stays; then change the selection")
        self.stop_plot_button.setEnabled(False)
        layout.addWidget(self.stop_plot_button)
        return panel

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        folders_group = QtWidgets.QGroupBox("Folders")
        form = QtWidgets.QFormLayout(folders_group)
        self._folder_edits: dict[str, QtWidgets.QLineEdit] = {}
        for key, label, tip in (
            ("saxs", "SAXS 1D", "Default: SAXS/Averaged"),
            ("waxs", "WAXS 1D", "Default: WAXS/Averaged"),
            ("pe", "PE 1D", "Default: PE/Averaged"),
            ("processed", "Averaged →", "Where averaged curves are written. Default: Processed"),
            ("merged", "Merged →", "Where merged curves are written. Default: SWAXS/Merged"),
        ):
            edit = QtWidgets.QLineEdit()
            edit.setToolTip(tip)
            edit.editingFinished.connect(self._on_folders_edited)
            self._folder_edits[key] = edit
            form.addRow(label, self._row(edit, self._button(
                "…", lambda _=False, k=key: self._browse_folder(k))))
        layout.addWidget(folders_group)

        plot_group = QtWidgets.QGroupBox("Plot")
        plot_form = QtWidgets.QFormLayout(plot_group)
        self._style_box = QtWidgets.QComboBox()
        self._style_box.addItems(PLOT_STYLES)
        self._style_box.currentTextChanged.connect(lambda _t: self.redraw())
        plot_form.addRow("Style", self._style_box)
        self._show_saxs = QtWidgets.QCheckBox("SAXS")
        self._show_waxs = QtWidgets.QCheckBox("WAXS")
        self._error_check = QtWidgets.QCheckBox("Error bars")
        self._legend_check = QtWidgets.QCheckBox("Legend")
        for box, on in ((self._show_saxs, True), (self._show_waxs, True),
                        (self._error_check, False), (self._legend_check, True)):
            box.setChecked(on)
            box.toggled.connect(lambda _on: self.redraw())
        plot_form.addRow(self._row(self._show_saxs, self._show_waxs))
        plot_form.addRow(self._row(self._error_check, self._legend_check))
        layout.addWidget(plot_group)

        avg_group = QtWidgets.QGroupBox("Average")
        avg_layout = QtWidgets.QVBoxLayout(avg_group)
        avg_layout.addWidget(self._button(
            "Average ticked shots", self.average_checked,
            "For each measurement, average its ticked shots (SAXS and WAXS separately) "
            "and write <name>.avg to the Averaged → folder"))
        self._write_avg_check = QtWidgets.QCheckBox("Write .avg files")
        self._write_avg_check.setChecked(True)
        avg_layout.addWidget(self._write_avg_check)
        layout.addWidget(avg_group)

        merge_group = QtWidgets.QGroupBox("Merge SAXS + WAXS")
        merge_form = QtWidgets.QFormLayout(merge_group)
        self._q1_spin = self._number(0.84, 4, "Merge point: SAXS below, scaled WAXS above")
        self._q2_spin = self._number(0.88, 4, "End of the overlap window used for the fit")
        for spin in (self._q1_spin, self._q2_spin):
            spin.valueChanged.connect(lambda _v: self._update_q_lines())
        merge_form.addRow("q1 (red)", self._q1_spin)
        merge_form.addRow("q2 (blue)", self._q2_spin)
        self._show_q_check = QtWidgets.QCheckBox("Show q1/q2 lines")
        self._show_q_check.toggled.connect(lambda _on: self._update_q_lines())
        merge_form.addRow(self._row(self._show_q_check, self._button(
            "Default q range", self.set_default_q_range,
            "q1 = lowest WAXS q, q2 = highest SAXS q, from the first ticked measurement")))
        self._alpha_spin = self._number(1.0, 6, "WAXS scale factor")
        self._beta_spin = self._number(0.0, 6, "WAXS offset")
        self._fix_alpha = QtWidgets.QCheckBox("Fix α")
        self._fix_beta = QtWidgets.QCheckBox("Fix β")
        # Fixed (at 0) by default: when WAXS is featureless in the overlap,
        # alpha and beta are nearly degenerate and a free beta makes alpha
        # meaningless (see the README's fitting tip).
        self._fix_beta.setChecked(True)
        merge_form.addRow("α", self._row(self._alpha_spin, self._fix_alpha))
        merge_form.addRow("β", self._row(self._beta_spin, self._fix_beta))
        merge_form.addRow(self._button(
            "Merge ticked measurements", self.merge_checked,
            "For each ticked measurement: merge the average of its ticked SAXS shots with "
            "that of its WAXS shots; writes SW<name>.dat to the Merged → folder"))
        merge_form.addRow(self._button(
            "Merge ticked shots individually", self.merge_checked_individually,
            "Merge each ticked shot's own SAXS with its own WAXS -- no averaging; "
            "writes SW<shot>.dat per shot to the Merged → folder"))
        merge_form.addRow(self._button(
            "Merge two curves…", self.merge_two_curves_dialog,
            "Merge any two plotted curves (e.g. extra files); the lower-q one is kept below q1"))
        layout.addWidget(merge_group)

        extra_group = QtWidgets.QGroupBox("Extra files")
        extra_layout = QtWidgets.QVBoxLayout(extra_group)
        extra_layout.addWidget(self._row(
            self._button("Add files…", self._on_add_extra, "Plot any .dat / .avg files (dashed)"),
            self._button("Clear", self._clear_extra),
        ))
        layout.addWidget(extra_group)

        messages_group = QtWidgets.QGroupBox("Messages")
        messages_layout = QtWidgets.QVBoxLayout(messages_group)
        # Read-only rich text: scrolls, and can be selected and copied.  Each
        # run is added below the last under a timestamped heading.
        self.messages = QtWidgets.QTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMinimumHeight(6 * self.messages.fontMetrics().lineSpacing() + 12)
        self.messages.setPlaceholderText("Results of averaging and merging appear here.")
        messages_layout.addWidget(self.messages)
        messages_layout.addWidget(self._button("Clear", self.messages.clear,
                                               "Clear the message history"))
        layout.addWidget(messages_group)
        layout.addStretch(1)
        return panel

    # -- loading -------------------------------------------------------------

    def _on_open_log(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open measurement Log file", self._session.start_directory(),
            "All files (*);;Log files (*log* *.txt)")
        if path:
            self.load_log(path)

    def load_log(self, path: str) -> bool:
        try:
            entries, beamline = parse_log(path)
        except OSError as exc:
            QtWidgets.QMessageBox.critical(self, "Could not read Log file", str(exc))
            return False
        if not entries:
            QtWidgets.QMessageBox.warning(self, "No measurements",
                                          f"{os.path.basename(path)} has no #Z lines.")
            return False
        self.dates = {entry.stem: entry.date for entry in entries}
        self._set_source(os.path.dirname(os.path.abspath(path)),
                         [entry.stem for entry in entries],
                         f"Log: {path}" + (f" ({beamline})" if beamline else ""))
        self._remember_source("log", path)
        return True

    def _on_open_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Folder of 1-D data files", self._session.start_directory())
        if folder:
            self.load_folder(folder)

    def load_folder(self, folder: str) -> bool:
        """List the data files of ``folder``.

        Any folder: every .dat / .avg / .txt / .csv / .chi / .xy file in it is
        listed, S files paired with their W twins from the same folder.  A
        measurement folder with no data files of its own but a SAXS/Averaged
        subfolder is read as before (its SAXS / WAXS / PE Averaged folders).
        """
        names = files_in_folder(folder)
        if names:
            self.dates = {}
            self._set_source(folder, names, f"Folder: {folder} ({len(names)} files)",
                             folders=DataFolders.single_folder(folder))
            self._remember_source("folder", folder)
            return True
        return self._load_measurement_root(folder)

    def _load_measurement_root(self, root: str) -> bool:
        folders = DataFolders.defaults(root)
        stems = stems_in_folder(folders.saxs) + [s for s in stems_in_folder(folders.pe)
                                                 if s[:1].upper() == "P"]
        if not stems:
            QtWidgets.QMessageBox.warning(
                self, "No data", f"No 1-D data files in {root}, and none in "
                f"{folders.saxs} or {folders.pe}.")
            return False
        self.dates = {}
        self._set_source(root, stems, f"Folder: {root} (no Log file)")
        self._remember_source("root", root)
        return True

    # -- updating the list (a Log file still being written) -----------------------

    def _remember_source(self, kind: str, path: str) -> None:
        self._source_kind = (kind, path)
        self._update_button.setEnabled(True)
        self._auto_update_check.setEnabled(True)

    def _on_auto_update(self, on: bool) -> None:
        if on:
            self._auto_timer.start()
        else:
            self._auto_timer.stop()

    def _read_source(self) -> tuple[list[str], dict[str, str], str] | None:
        """(stems, dates, description) read again from the current source."""
        kind, path = self._source_kind
        if kind == "log":
            entries, beamline = parse_log(path)
            return ([e.stem for e in entries], {e.stem: e.date for e in entries},
                    f"Log: {path}" + (f" ({beamline})" if beamline else ""))
        if kind == "folder":
            names = files_in_folder(path)
            return names, {}, f"Folder: {path} ({len(names)} files)"
        folders = self.folders or DataFolders.defaults(path)
        stems = stems_in_folder(folders.saxs) + [s for s in stems_in_folder(folders.pe) if s[:1].upper() == "P"]
        return stems, {}, f"Folder: {path} (no Log file)"

    def update_list(self, quiet: bool = False) -> tuple[int, int]:
        """Read the Log file (or folder) again and add what is new.

        Kept: ticked shots, expanded measurements, the filter, the folders as
        edited, averages and merges, and every curve already read.  A
        measurement whose shots were all ticked gets its new shots ticked too.
        Returns (new measurements, new shots).
        """
        if self._source_kind is None:
            return 0, 0
        try:
            read = self._read_source()
        except OSError as exc:
            if not quiet:
                self._report("Update list", [("error", f"cannot read {self._source_kind[1]}: {exc}")])
            return 0, 0
        stems, dates, description = read
        old_shots = {key: list(shots) for key, shots in
                     ((m.key, m.shots) for m in self.measurements)}
        old_stems = {stem for shots in old_shots.values() for stem in shots}
        checked = self.checked_shots()
        fully_checked = {key for key, stems_ in checked.items() if len(stems_) == len(old_shots.get(key, []))}
        expanded = {self.tree.topLevelItem(i).data(0, ROLE_KEY) for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        new_stems = [stem for stem in stems if stem not in old_stems]
        if not new_stems and len(stems) == len(old_stems):
            self.dates.update(dates)
            if not quiet:
                self._report("Update list", [("ok", "No new measurements or shots.")])
            return 0, 0

        # Curves that were missing before may exist now: forget the misses only.
        self._cache = {path: curve for path, curve in self._cache.items() if curve is not None}
        self.dates = dates or self.dates
        self.measurements = group_measurements(stems)
        self.source = description
        self._source_label.setText(description)
        self._fill_tree()
        self._updating = True
        try:
            for index in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(index)
                key = top.data(0, ROLE_KEY)
                ticked = set(checked.get(key, []))
                for child_index in range(top.childCount()):
                    child = top.child(child_index)
                    stem = child.data(0, ROLE_STEM)
                    if stem in ticked or (key in fully_checked and stem not in old_stems):
                        child.setCheckState(0, QtCore.Qt.CheckState.Checked)
                top.setExpanded(key in expanded)
        finally:
            self._updating = False
        self._apply_filter()
        new_measurements = len([m for m in self.measurements if m.key not in old_shots])
        self.redraw()
        message = f"{new_measurements} new measurement(s), {len(new_stems)} new shot(s)"
        self._report("Update list", [("ok", message)])
        self.status_message.emit(f"List updated: {message}")
        return new_measurements, len(new_stems)

    def _set_source(self, root: str, stems: list[str], description: str,
                    folders: DataFolders | None = None) -> None:
        self.folders = folders or DataFolders.defaults(root)
        self.source = description
        self._cache.clear()
        self.averages.clear()
        self.merged.clear()
        self.merged_shots.clear()
        for key, edit in self._folder_edits.items():
            edit.setText(getattr(self.folders, key))
        self.measurements = group_measurements(stems)
        self._source_label.setText(description)
        self._fill_tree()
        self.redraw()
        shots = sum(len(m.shots) for m in self.measurements)
        self.status_message.emit(f"{len(self.measurements)} measurements, {shots} shots")

    def _fill_tree(self) -> None:
        self._updating = True
        try:
            self.tree.clear()
            for measurement in self.measurements:
                top = QtWidgets.QTreeWidgetItem([measurement.label, ""])
                top.setData(0, ROLE_KEY, measurement.key)
                top.setFlags(top.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                             | QtCore.Qt.ItemFlag.ItemIsAutoTristate)
                top.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
                for stem in measurement.shots:
                    name = parse_name(stem)
                    child = QtWidgets.QTreeWidgetItem(
                        [f"#{int(name.serial2)}  {stem}" if name.serial2 else stem,
                         self.dates.get(stem, "")])
                    child.setData(0, ROLE_STEM, stem)
                    child.setFlags(child.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    child.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
                    top.addChild(child)
                self.tree.addTopLevelItem(top)
        finally:
            self._updating = False
        self._apply_filter()

    def _apply_filter(self) -> None:
        words = self._filter_edit.text().split()
        shown = 0
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            key = item.data(0, ROLE_KEY) or ""
            visible = all(word.lower() in key.lower() for word in words)
            item.setHidden(not visible)
            shown += visible
        self._count_label.setText(f"{shown} of {self.tree.topLevelItemCount()} measurements shown")

    def _check_all(self, on: bool) -> None:
        state = QtCore.Qt.CheckState.Checked if on else QtCore.Qt.CheckState.Unchecked
        self._updating = True
        try:
            for index in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(index)
                if on and item.isHidden():
                    continue
                item.setCheckState(0, state)
        finally:
            self._updating = False
        self.redraw()

    def _on_item_changed(self, _item, _column) -> None:
        if not self._updating:
            # Drawn once, after Qt has finished this round of tick changes
            # (a measurement's shots all change in one go).
            self._redraw_timer.start()

    # -- folders -------------------------------------------------------------

    def _browse_folder(self, key: str) -> None:
        start = self._folder_edits[key].text() or self._session.start_directory()
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose folder", start)
        if folder:
            self._folder_edits[key].setText(folder)
            self._on_folders_edited()

    def _on_folders_edited(self) -> None:
        if self.folders is None:
            self.folders = DataFolders.defaults("")
        for key, edit in self._folder_edits.items():
            setattr(self.folders, key, edit.text().strip())
        self._cache.clear()
        self.redraw()

    # -- data access -----------------------------------------------------------

    def _curve(self, path: str | None) -> Curve | None:
        if not path:
            return None
        if path not in self._cache:
            try:
                self._cache[path] = read_curve(path) if os.path.isfile(path) else None
            except (OSError, ValueError):
                self._cache[path] = None
        return self._cache[path]

    def checked_shots(self) -> dict[str, list[str]]:
        """Measurement key -> its ticked shot stems (visible measurements only)."""
        result: dict[str, list[str]] = {}
        for index in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(index)
            if top.isHidden():
                continue
            stems = [top.child(i).data(0, ROLE_STEM) for i in range(top.childCount())
                     if top.child(i).checkState(0) == QtCore.Qt.CheckState.Checked]
            if stems:
                result[top.data(0, ROLE_KEY)] = stems
        return result

    # -- plotting ------------------------------------------------------------

    def stop_plotting(self) -> None:
        """Stop the plot in progress (curves drawn so far stay) -- and any redraw
        already waiting to start, so the plot really stops."""
        self._redraw_timer.stop()
        if self._plotting:
            self._stop_plot = True
            self._replot = False

    def _plot_checkpoint(self, done: int, total: int, what: str) -> bool:
        """Between curves: keep the window responsive once plotting is slow.
        Returns True when the plot must end now (Stop, or the selection changed)."""
        now = time.monotonic()
        if now - self._last_events >= PLOT_EVENTS_INTERVAL_S:
            self._last_events = now
            if not self.stop_plot_button.isEnabled():
                self.stop_plot_button.setEnabled(True)
            self._plot_progress.setText(f"{what} {done} / {total} curves…")
            QtWidgets.QApplication.processEvents()
        return self._stop_plot or self._replot

    def redraw(self) -> None:
        """Read and plot the ticked curves.

        Can be stopped: once it takes longer than ``PLOT_EVENTS_INTERVAL_S``,
        events are processed between curves, so **Stop plotting** (keep what is
        drawn) and the tick boxes still respond.  A change of selection while
        plotting starts the plot again with the new selection.
        """
        if self._plotting:
            self._replot = True            # picked up by the loop below
            return
        self._redraw_timer.stop()          # this redraw covers any pending one
        self._plotting = True
        self._plot_started = self._last_events = time.monotonic()
        try:
            while True:
                self._replot = False
                self._stop_plot = False
                self._redraw_once()
                if self._stop_plot or not self._replot:
                    break
        finally:
            self._plotting = False
            self.stop_plot_button.setEnabled(False)
            self._plot_progress.setText("")

    def _redraw_once(self) -> None:
        items = []
        self.plotted = {}
        colours = [f"C{i % 10}" for i in range(10)]
        missing = []
        stopped = False
        wanted = 0
        if self.folders is not None:
            # One colour per shot (its SAXS and WAXS share it), so the odd one
            # out among repeats can be told apart; a measurement's average
            # takes the colour of its first shot.
            shot_number = 0
            checked = self.checked_shots()
            wanted = sum(len(stems) for stems in checked.values())
            for key, stems in checked.items():
                if stopped:
                    break
                colour = colours[shot_number % 10]
                for stem in stems:
                    if self._plot_checkpoint(shot_number, wanted, "Reading"):
                        if self._replot:
                            return                  # the selection changed: start again
                        stopped = True
                        break
                    shot_colour = colours[shot_number % 10]
                    shot_number += 1
                    if self._show_saxs.isChecked():
                        curve = self._curve(self.folders.saxs_file(stem))
                        if curve is not None:
                            items.append((stem, curve, shot_colour, "shot"))
                        else:
                            missing.append(stem)
                    waxs_path = self.folders.waxs_file(stem)
                    if waxs_path and self._show_waxs.isChecked():
                        curve = self._curve(waxs_path)
                        if curve is not None:
                            items.append(("W" + stem[1:], curve, shot_colour, "shot"))
                    if stem in self.merged_shots:
                        merged = self.merged_shots[stem]
                        items.append((merged.name, merged, shot_colour, "merged_shot"))
                saxs_avg, waxs_avg = self.averages.get(key, (None, None))
                if saxs_avg is not None and self._show_saxs.isChecked():
                    items.append((saxs_avg.name + ".avg", saxs_avg, colour, "avg"))
                if waxs_avg is not None and self._show_waxs.isChecked():
                    items.append((waxs_avg.name + ".avg", waxs_avg, colour, "avg"))
                if key in self.merged:
                    items.append((self.merged[key].name, self.merged[key], colour, "merged"))
        for number, curve in enumerate(self.extras):
            items.append((curve.name, curve, colours[(number + 5) % 10], "extra"))
        q_lines = ((self._q1_spin.value(), self._q2_spin.value())
                   if self._show_q_check.isChecked() else None)
        drawn = self.plot.draw(items, self._style_box.currentText(), self._error_check.isChecked(),
                               self._legend_check.isChecked(), q_lines, self._picked,
                               checkpoint=lambda i, n: self._plot_checkpoint(i, n, "Drawing"))
        if self._replot:
            return
        stopped = stopped or self._stop_plot
        self.plotted = {label: curve for label, curve, _c, _k in items[:drawn]}
        self.plot_stopped = stopped
        if stopped:
            message = (f"Plotting stopped: {drawn} curve(s) shown of the {wanted} ticked shot(s) and "
                       "their averages -- change the selection to plot again.")
            self._report("Plotting stopped", [("warn", message)])
            self.status_message.emit(message)
        elif missing:
            self.status_message.emit(f"{len(missing)} ticked shot(s) have no 1-D file, e.g. "
                                     f"{self.folders.saxs_file(missing[0])}")

    # -- picking outliers --------------------------------------------------------

    def _on_curve_picked(self, label: str) -> None:
        self._picked = label
        stem = label if label in self._all_stems() else ("S" + label[1:] if label[:1] == "W" else "")
        item = self._find_shot_item(stem)
        self._untick_button.setEnabled(item is not None)
        if item is not None:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
            self.status_message.emit(f"Picked {label} — 'Untick picked' removes it from the "
                                     "plot and the average")
        else:
            self.status_message.emit(f"Picked {label}")
        self.redraw()

    def _all_stems(self) -> set[str]:
        return {stem for m in self.measurements for stem in m.shots}

    def _find_shot_item(self, stem: str):
        if not stem:
            return None
        for index in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(index)
            for i in range(top.childCount()):
                if top.child(i).data(0, ROLE_STEM) == stem:
                    return top.child(i)
        return None

    def remove_curve(self, label: str) -> None:
        """Right click on a curve: take it off the plot.

        A shot's curve (SAXS or its WAXS twin) unticks the shot -- both of its
        curves go, and it leaves the average.  An average, merged curve or
        extra file is removed from the plot (files on disk are untouched).
        """
        stems = self._all_stems()
        stem = label if label in stems else ("S" + label[1:] if label[:1] == "W" else "")
        if stem in stems:
            item = self._find_shot_item(stem)
            if item is not None:
                if self._picked in (label, stem, "W" + stem[1:]):
                    self._picked = ""
                    self._untick_button.setEnabled(False)
                self._updating = True
                try:
                    item.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
                finally:
                    self._updating = False
                self.redraw()
                self.status_message.emit(f"Removed {stem} (SAXS and WAXS) from the plot "
                                         "and the average")
            return
        if label.endswith(".avg"):
            base = label[:-4]
            key = base if base[:1].upper() != "W" else "S" + base[1:]
            if key in self.averages:
                saxs, waxs = self.averages[key]
                self.averages[key] = (None, waxs) if base == key else (saxs, None)
                if self.averages[key] == (None, None):
                    del self.averages[key]
        for key, curve in list(self.merged.items()):
            if curve.name == label:
                del self.merged[key]
        for stem, curve in list(self.merged_shots.items()):
            if curve.name == label:
                del self.merged_shots[stem]
        self.extras = [curve for curve in self.extras if curve.name != label]
        self.redraw()
        self.status_message.emit(f"Removed {label} from the plot")

    def untick_picked(self) -> None:
        stem = self._picked if self._picked in self._all_stems() else "S" + self._picked[1:]
        item = self._find_shot_item(stem)
        if item is None:
            return
        self._picked = ""
        self._untick_button.setEnabled(False)
        self._updating = True
        try:
            item.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
        finally:
            self._updating = False
        self.redraw()
        self.status_message.emit(f"Removed {stem} (outlier)")

    # -- averaging -------------------------------------------------------------

    def _average_measurement(self, key: str, stems: list[str]):
        """(SAXS average, WAXS average) of the given shots; None where no files."""
        saxs = [c for c in (self._curve(self.folders.saxs_file(s)) for s in stems) if c is not None]
        waxs = [c for c in (self._curve(self.folders.waxs_file(s)) for s in stems) if c is not None]
        saxs_avg = average_curves(saxs, name=key) if saxs else None
        waxs_name = "W" + key[1:] if key[:1].upper() == "S" else None
        waxs_avg = average_curves(waxs, name=waxs_name) if waxs and waxs_name else None
        return saxs_avg, waxs_avg, stems

    def average_checked(self) -> list[str]:
        if self.folders is None:
            self.status_message.emit("Open a Log file or data folder first.")
            return []
        written, lines = [], []
        for key, stems in self.checked_shots().items():
            saxs_avg, waxs_avg, used = self._average_measurement(key, stems)
            if saxs_avg is None and waxs_avg is None:
                lines.append(("warn", f"{key}: no 1-D files found"))
                continue
            metas = [parse_meta_file(self.folders.meta_file(s))
                     if os.path.isfile(self.folders.meta_file(s)) else None for s in used]
            metadata = mean_metadata(metas)
            self.averages[key] = (saxs_avg.curve if saxs_avg else None,
                                  waxs_avg.curve if waxs_avg else None)
            for average in (saxs_avg, waxs_avg):
                if average is None:
                    continue
                if self._write_avg_check.isChecked():
                    path = os.path.join(self.folders.processed, average.curve.name + ".avg")
                    write_average(path, average, metadata)
                    written.append(path)
            lines.append(("ok", f"{key}: {len(used)} shot(s) averaged"
                          + (" (q interpolated)" if saxs_avg and saxs_avg.interpolated else "")))
        self.redraw()
        if not lines:
            lines.append(("warn", "Tick some shots first."))
        if written:
            lines.append(("ok", f"Written to {self.folders.processed}"))
        self._report("Average ticked shots", lines)
        self.status_message.emit(f"Averaged {len(lines)} measurement(s)")
        return written

    # -- merging ---------------------------------------------------------------

    def _update_q_lines(self) -> None:
        self.plot.set_q_lines(self._q1_spin.value(), self._q2_spin.value(),
                              self._show_q_check.isChecked())

    def set_default_q_range(self) -> None:
        pair = self._first_pair()
        if pair is None:
            self.status_message.emit("Tick a measurement with SAXS and WAXS data first.")
            return
        q1, q2 = default_q_range(*pair)
        self._q1_spin.setValue(q1)
        self._q2_spin.setValue(q2)
        self._show_q_check.setChecked(True)

    def _first_pair(self):
        for key, stems in self.checked_shots().items():
            saxs, waxs, _ = self._average_measurement(key, stems)
            if saxs is not None and waxs is not None:
                return saxs.curve, waxs.curve
        return None

    def _fit(self, saxs: Curve, waxs: Curve):
        return fit_merge(saxs, waxs, self._q1_spin.value(), self._q2_spin.value(),
                         self._fix_alpha.isChecked(), self._fix_beta.isChecked(),
                         self._alpha_spin.value(), self._beta_spin.value())

    def merge_checked(self) -> list[str]:
        """Merge each ticked measurement's averaged SAXS and WAXS (batch)."""
        if self.folders is None:
            self.status_message.emit("Open a Log file or data folder first.")
            return []
        written, lines = [], []
        for key, stems in self.checked_shots().items():
            if key[:1].upper() == "P":
                lines.append(("warn", f"{key}: PE measurement, no WAXS to merge"))
                continue
            saxs_avg, waxs_avg, used = self._average_measurement(key, stems)
            if saxs_avg is None or waxs_avg is None:
                lines.append(("warn", f"{key}: SAXS or WAXS file missing, skipped"))
                continue
            # One shot: name the result after the shot itself, as SWAXSmerge did.
            saxs_name = strip_data_extension(used[0]) if len(used) == 1 else key
            try:
                fit = self._fit(saxs_avg.curve, waxs_avg.curve)
            except MergeError as exc:
                lines.append(("error", f"{key}: {exc}"))
                continue
            merged, path = self._write_merge(saxs_avg.curve, waxs_avg.curve, saxs_name, fit)
            self.merged[key] = merged
            written.append(path)
            lines.append(("ok", f"{key}: α = {fit.alpha:.5f}, β = {fit.beta:.5g}"
                          + (f" (average of {len(used)})" if len(used) > 1 else "")))
            self._alpha_spin.setValue(fit.alpha)
            self._beta_spin.setValue(fit.beta)
        self.redraw()
        if not lines:
            lines.append(("warn", "Tick some measurements first."))
        if written:
            lines.append(("ok", f"{len(written)} merged file(s) in {self.folders.merged}"))
        self._report("Merge ticked measurements", lines)
        self.status_message.emit(f"Merged {len(written)} measurement(s)")
        return written

    def _write_merge(self, saxs: Curve, waxs: Curve, saxs_name: str, fit):
        """Build ``SW<name>.dat`` from a fitted pair, write it and log it."""
        q1, q2 = self._q1_spin.value(), self._q2_spin.value()
        name = merged_name(saxs_name)
        merged = build_merged(saxs, waxs, q1, fit, name=name)
        path = os.path.join(self.folders.merged, name + ".dat")
        waxs_name = "W" + saxs_name[1:]
        write_merged(path, merged, saxs_name, waxs_name, fit, q1, q2)
        append_merge_log(self.folders.merged, saxs_name, waxs_name, fit, q1, q2)
        return merged, path

    def merge_checked_individually(self) -> list[str]:
        """Merge every ticked shot's own SAXS and WAXS -- no averaging.

        Each shot gets its own fit (alpha, beta) with the current q1/q2 and
        Fix settings, and its own ``SW<shot>.dat`` -- SWAXSmerge's batch, which
        worked shot by shot.
        """
        if self.folders is None:
            self.status_message.emit("Open a Log file or data folder first.")
            return []
        written, lines, alphas = [], [], []
        for key, stems in self.checked_shots().items():
            if key[:1].upper() == "P":
                lines.append(("warn", f"{key}: PE measurement, no WAXS to merge"))
                continue
            for stem in stems:
                saxs = self._curve(self.folders.saxs_file(stem))
                waxs = self._curve(self.folders.waxs_file(stem))
                name = strip_data_extension(stem)
                if saxs is None or waxs is None:
                    lines.append(("warn", f"{name}: SAXS or WAXS file missing, skipped"))
                    continue
                try:
                    fit = self._fit(saxs, waxs)
                except MergeError as exc:
                    lines.append(("error", f"{name}: {exc}"))
                    continue
                merged, path = self._write_merge(saxs, waxs, name, fit)
                self.merged_shots[stem] = merged
                written.append(path)
                alphas.append(fit.alpha)
                lines.append(("ok", f"{name}: α = {fit.alpha:.5f}, β = {fit.beta:.5g}"))
                self._alpha_spin.setValue(fit.alpha)
                self._beta_spin.setValue(fit.beta)
        self.redraw()
        if not lines:
            lines.append(("warn", "Tick some shots first."))
        if len(alphas) > 1:
            # A quick consistency check across shots of the same setup.
            lines.append(("ok", f"α over {len(alphas)} shots: mean {np.mean(alphas):.5f}, "
                                f"spread {np.std(alphas):.2g}"))
        if written:
            lines.append(("ok", f"{len(written)} merged file(s) in {self.folders.merged}"))
        self._report("Merge ticked shots individually", lines)
        self.status_message.emit(f"Merged {len(written)} shot(s) individually")
        return written

    def merge_two_curves_dialog(self) -> None:
        labels = list(self.plotted)
        if len(labels) < 2:
            self.status_message.emit("Plot at least two curves first.")
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Merge curves")
        box = QtWidgets.QVBoxLayout(dialog)
        box.addWidget(QtWidgets.QLabel(
            "Two curves: they are merged with each other.\n"
            "More: each S… curve is merged with its W… twin."))
        listing = QtWidgets.QListWidget()
        listing.addItems(labels)
        listing.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.MultiSelection)
        listing.setStyleSheet(SELECTION_STYLE)
        box.addWidget(listing)
        box.addWidget(self._row(
            self._button("Select all", listing.selectAll),
            self._button("Clear", listing.clearSelection),
        ))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        self.merge_dialog = dialog          # reachable from tests
        self.merge_dialog_list = listing
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        self.merge_selected_curves([item.text() for item in listing.selectedItems()])

    def merge_selected_curves(self, chosen: list[str]) -> list[str]:
        """Two labels: merge them.  More: merge every S/W twin pair among them."""
        if len(chosen) < 2:
            self.status_message.emit("Select at least two curves.")
            return []
        if len(chosen) == 2:
            path = self.merge_two_curves(*chosen)
            return [path] if path else []
        pairs, unpaired = pair_saxs_waxs(chosen)
        written, lines = [], []
        for saxs, waxs in pairs:
            path = self.merge_two_curves(saxs, waxs, report=False)
            if path:
                written.append(path)
                lines.append(("ok", f"{saxs} + {waxs} → {os.path.basename(path)}"))
            else:
                lines.append(("error", f"{saxs} + {waxs}: {self._last_merge_error}"))
        if unpaired:
            lines.append(("warn", "No S/W twin, not merged: " + ", ".join(unpaired)))
        if not lines:
            lines.append(("warn", "No S/W pairs among the selection."))
        self._report("Merge curves (S/W pairs)", lines)
        self.status_message.emit(f"Merged {len(written)} pair(s)")
        return written

    def merge_two_curves(self, label_a: str, label_b: str, report: bool = True) -> str:
        """SWAXSmerge's 'Merge Two Curves': the lower-q curve (by median q) is
        kept below q1; q1/q2 move into the overlap if they lie outside it."""
        a, b = self.plotted[label_a], self.plotted[label_b]
        (low, low_name), (high, high_name) = sorted(
            [(a, label_a), (b, label_b)], key=lambda pair: np.median(pair[0].q))
        overlap = (max(low.q.min(), high.q.min()), min(low.q.max(), high.q.max()))
        if overlap[0] >= overlap[1]:
            return self._merge_failed(f"No q overlap between {low_name} and {high_name}.",
                                      report)
        q1, q2 = self._q1_spin.value(), self._q2_spin.value()
        if q1 < overlap[0] or q2 > overlap[1] or q1 >= q2:
            q1, q2 = overlap
            self._q1_spin.setValue(q1)
            self._q2_spin.setValue(q2)
        try:
            fit = self._fit(low, high)
        except MergeError as exc:
            return self._merge_failed(f"{low_name} + {high_name}: {exc}", report)
        base = os.path.splitext(low_name)[0]
        merged = build_merged(low, high, q1, fit, name=base + "_merged")
        folder = (self.folders.merged if self.folders is not None and self.folders.merged
                  else self._session.start_directory())
        path = os.path.join(folder, merged.name + ".dat")
        write_merged(path, merged, low_name, high_name, fit, q1, q2)
        self.extras.append(merged)
        self._alpha_spin.setValue(fit.alpha)
        self._beta_spin.setValue(fit.beta)
        self.redraw()
        if report:
            self._report("Merge two curves", [
                ("ok", f"{low_name} + {high_name}: α = {fit.alpha:.5f}, β = {fit.beta:.5g}"),
                ("ok", f"Written to {path}"),
            ])
        return path

    def _merge_failed(self, message: str, report: bool) -> str:
        self._last_merge_error = message
        if report:
            self._report("Merge two curves", [("error", message)])
        self.status_message.emit(message)
        return ""

    #: Colours of message lines by level ("ok" lines use the normal text colour).
    MESSAGE_COLOURS = {"warn": "#c86400", "error": "#c8281e"}

    def _report(self, title: str, lines: list[tuple[str, str]]) -> None:
        """Append one run to the Messages box: a timestamped heading, then one
        line per item -- orange for skipped ("warn"), red for failed ("error")."""
        import datetime
        import html

        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        parts = [f"<b>{stamp} — {html.escape(title)}</b>"]
        for level, text in lines:
            colour = self.MESSAGE_COLOURS.get(level)
            text = html.escape(text)
            parts.append(f"<span style='color:{colour}'>{text}</span>" if colour else text)
        self.messages.append("<br>".join(parts))
        bar = self.messages.verticalScrollBar()
        bar.setValue(bar.maximum())          # newest entry in view

    # -- extra files -----------------------------------------------------------

    def _on_add_extra(self) -> None:
        start = (self.folders.processed if self.folders and os.path.isdir(self.folders.processed)
                 else self._session.start_directory())
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Add 1-D files", start, "1-D data (*.dat *.avg *.txt);;All files (*)")
        for path in paths:
            self.add_extra(path)

    def add_extra(self, path: str) -> bool:
        try:
            self.extras.append(read_curve(path))
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "Could not read file",
                                          f"{os.path.basename(path)}: {exc}")
            return False
        self.redraw()
        return True

    def _clear_extra(self) -> None:
        self.extras.clear()
        self.redraw()

    # -- helpers for tests and scripting ----------------------------------------

    def set_checked(self, stems: list[str], on: bool = True) -> None:
        state = QtCore.Qt.CheckState.Checked if on else QtCore.Qt.CheckState.Unchecked
        self._updating = True
        try:
            for stem in stems:
                item = self._find_shot_item(stem)
                if item is not None:
                    item.setCheckState(0, state)
        finally:
            self._updating = False
        self.redraw()
