"""Editable layout prototype for the pySAXSproc main window.

Run it, look at it, change the numbers and lists in the EDIT ME block below,
run it again.  Nothing here is wired to real data -- every widget is a
placeholder -- so you cannot break anything by experimenting.

    python tools/layout_prototype.py

In Spyder: open this file and press F5.  (If Spyder's IPython console
complains about an already-running Qt loop, use Run > Configuration per file
> "Execute in an external system terminal", or just run it from a terminal.)

Three things make this editable rather than read-only:

1.  WIDTHS below holds every pixel number in the layout.
2.  The *_FIELDS / CONVERSION_SECTIONS lists describe the contents of each
    group.  Move a tuple from one list to another and the field moves with
    it; delete a tuple and the field is gone; reorder them and the rows
    reorder.
3.  The columns are real splitters, so you can also just drag the dividers
    with the mouse.  Press "Print widths" in the toolbar and the current
    sizes are printed to the console, ready to paste back into WIDTHS.

Field tuples are (label, kind, *args):

    ("Detector", "combo",  ["Eiger9M", "Pilatus2M"])
    ("SDD",      "spin",   2000.0, 1, "mm")      value, decimals, suffix
    ("",         "spins",  [("Band", 50, 0, "px"), ("R peak", 0.9, 2, "")])
    ("Size",     "text",   "3108 x 3262 px")
    ("",         "check",  "use mask")
    ("",         "checks", ["polarisation", "air path"])
    ("Refine +-", "checkspins", [("X", 50), ("Y", 50)])
    ("",         "buttons", ["Load setup file...", "Check current image"])
    ("",         "radios", ["Pixel based", "Linear Q array"])
    ("q det",    "range",  0.0, 1.0, 3)          low, high, decimals

A group can also come from a Qt Designer file instead of a field list -- see
UI_FILES below and docs/designer.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Designer files live in pySAXSproc/ui, this script in pySAXSproc/tools.
UI_DIR = Path(__file__).resolve().parent.parent / "ui"

# --------------------------------------------------------------------------
# EDIT ME -- everything below this line up to "END EDIT ME" is yours to change
# --------------------------------------------------------------------------

WIDTHS = {
    "window": 1920,          # total window width
    "window_height": 1040,
    "browser": 200,
    "display": 180,
    "panel": 500,            # Geometry + Calibration + Conversion column
    "geometry": 220,         # inside the panel
    "calibration": 280,      # inside the panel
    # Each of the two Conversion columns.  This one is a hard width, so keep
    # 2 * conv_column + 35 <= panel or the panel grows a horizontal scrollbar.
    "conv_column": 230,
    "label": 58,             # right-aligned label gutter inside a group
    "field": 62,             # default numeric field width
    "field_narrow": 44,
}

SHOW_PANEL_AT_START = True   # False = plain viewing mode

# Groups that come from a Qt Designer file rather than from the field lists
# below.  Set a value to None (or delete the line) to go back to the field
# list; the field list is also used automatically if the file is missing, so
# the prototype still runs on a machine that has no ui/ directory.
UI_FILES = {
    "geometry": "geometry.ui",
    "calibration": "calibration.ui",
    "conversion": "conversion.ui",
}

# Print the object names found in each loaded .ui file.  Those names are the
# contract between Designer and the real application code, so it is worth
# seeing them change when you rename something in Designer.
PRINT_UI_NAMES = True

# Buttons are padded generously by default, which costs width in a 220-280 px
# group.  Loosen or tighten this if a button row wraps or looks cramped.
BUTTON_STYLE = "QPushButton { padding: 2px 7px; }"

GEOMETRY_FIELDS = [
    ("Detector", "combo", ["Eiger9M", "Pilatus2M", "Pilatus300k", "PE1621"]),
    ("Size", "text", "3108 x 3262 px"),
    ("Pixel", "spin", 0.075, 3, "mm"),
    ("Beamline", "combo", ["12-ID-B APS", "LiX NSLS-II", "CMS NSLS-II"]),
    ("Energy", "spin", 13.30, 2, "keV"),
    ("lambda", "text", "0.9322 A"),
    ("Beam X", "spin", 1433.0, 1, "px"),
    ("Beam Y", "spin", 203.0, 1, "px"),
    ("SDD", "spin", 2000.0, 1, "mm"),
    ("Pitch", "spin", 0.0, 3, "deg"),
    ("", "buttons", ["Load setup file..."]),
    ("", "buttons", ["Check current image"]),
]

CALIBRATION_FIELDS_TOP = [
    ("Standard", "combo", ["AgBeh_SAXS", "AgBeh_WAXS", "LaB6", "Si"]),
    ("Mask", "check", "use"),
    ("", "text", "Eiger9M_goodpix.bmp"),
]

# Ring list shown under the fields above.  (Q value, fit?) -- the predicted
# radius and residual columns were deliberately dropped.
CALIBRATION_RINGS = [
    (0.10763, True),
    (0.21526, True),
    (0.32289, True),
    (0.43052, True),
    (0.53815, True),
    (0.64578, True),
    (0.75341, True),
    (0.86104, True),
    (0.96867, False),
]
CALIBRATION_RING_ROWS_VISIBLE = 6   # height of the ring list, in rows

CALIBRATION_FIELDS_BOTTOM = [
    ("Refine +-", "checkspins", [("X", 50), ("Y", 50)]),
    ("", "checkspins", [("SDD", 50), ("pitch", 0)]),
    ("", "spins", [("Band", 50, 0, "px"), ("R peak", 0.9, 2, "")]),
    ("", "buttons", ["Draw rings", "Refine peaks", "Clear drawing"]),
    ("", "check", "auto update rings"),
]

CALIBRATION_STATUS = "chi2 0.42 - max |res| 0.5 px - 8 rings"

# (title, column 0 or 1, fields).  Move a section between columns by changing
# the number; reorder within a column by moving the whole entry.
CONVERSION_SECTIONS = [
    ("Maps & masks", 0, [
        ("", "check", "pixel mask"),
        ("", "text", "Eiger9M_goodpix.bmp"),
        ("", "buttons", ["Make", "Load", "ROI..."]),
        ("", "checks", ["use ROI", "invert"]),
        ("q det", "range", 0.0, 1.0, 3),
        ("q mask", "range", 0.0, 2.0, 3),
        ("", "check", "sector"),
        ("sector", "range", 20.0, 160.0, 0),
        ("", "checks", ["invert sector"]),
        ("", "buttons", ["Calculate maps", "Plot"]),
    ]),
    ("Corrections", 0, [
        ("Offset", "spin", 0.0, 0, "cts"),
        ("valid", "range", -1.0, 1000000.0, 0),
        ("Thick.", "spin", 1.0, 2, "mm"),
        ("T", "spin", 1.0, 3, ""),
        ("Scale", "spin", 1.0, 3, ""),
        ("I0", "combo", ["none", "monitor", "transmission"]),
        ("", "check", "subtract background"),
        ("", "checks", ["polarisation", "air path"]),
        ("", "checks", ["detector path"]),
    ]),
    ("Output", 0, [
        ("", "radios", ["Ave", "Averaged", "Selected"]),
        ("", "text", ".../SAXS/Ave"),
        ("", "check", "save calibration with results"),
        ("", "buttons", ["H5 -> TIFF...", "Show maps"]),
    ]),
    ("Q array", 1, [
        ("", "radios", ["Pixel based", "Linear Q array", "Comb. linear Q",
                        "Log Q array", "Comb. log-linear Q"]),
        ("Q pts", "spin", 600.0, 0, ""),
        ("dQ1, Q2", "range", 0.00025, 0.1, 5),
        ("dQ2, Q3", "range", 0.0005, 0.35, 5),
        ("dQ3", "spin", 0.001, 5, ""),
        ("log Q2, pts", "range", 0.1, 100.0, 2),
        ("lin dQ2, Q3", "range", 0.002, 0.5, 4),
        ("lin dQ3", "spin", 0.004, 4, ""),
        ("", "buttons", ["Build index map"]),
        ("", "buttons", ["...from pre-defined q array"]),
    ]),
    ("Absolute intensity", 1, [
        ("Calibrant", "combo", ["None", "water", "glassy carbon"]),
        ("AbsIntStd", "combo", ["None"]),
        ("qStandard", "combo", ["None"]),
        ("Fit q", "range", 0.01, 0.5, 3),
        ("Coeff", "text", "1.0"),
        ("", "buttons", ["Select data..."]),
    ]),
]

PROCESS_BUTTONS = [
    ["Process current", "Process multiple..."],
    ["Save setup...", "Load setup..."],
]

TOOLBAR_TOGGLES = ["pan / zoom", "mask", "ROI"]
TOOLBAR_PANELS = ["Calibration", "Conversion"]

# --------------------------------------------------------------------------
# END EDIT ME -- below here is just the code that draws the above
# --------------------------------------------------------------------------

from PyQt6.QtCore import Qt                                    # noqa: E402
from PyQt6.QtWidgets import (                                  # noqa: E402
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMainWindow, QPushButton, QRadioButton,
    QScrollArea, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
    QToolBar, QVBoxLayout, QWidget,
)


def load_ui_group(key: str) -> QWidget | None:
    """Return the widget built from UI_FILES[key], or None to fall back.

    A missing entry, a missing file or a broken file all return None rather
    than raising, so an unfinished Designer edit cannot stop the prototype
    from starting -- it just reverts to the hand-written field list and says
    so on the console.
    """
    name = UI_FILES.get(key)
    if not name:
        return None

    path = UI_DIR / name
    if not path.exists():
        print(f"[ui] {path} not found -- using the {key.upper()} field list")
        return None

    try:
        from PyQt6 import uic
        widget = uic.loadUi(str(path))
    except Exception as error:                       # noqa: BLE001
        # Designer can write a file that uic refuses, e.g. a custom widget
        # it cannot resolve.  Say which file and carry on.
        print(f"[ui] could not load {path}: {error}")
        print(f"[ui] using the {key.upper()} field list instead")
        return None

    print(f"[ui] {key} loaded from {path.name}")
    if PRINT_UI_NAMES:
        names = [child.objectName()
                 for child in widget.findChildren(QWidget)
                 if child.objectName()]
        print(f"[ui]   {', '.join(names)}")
    return widget


def _spin(value: float, decimals: int, width: int) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(-1e9, 1e9)
    box.setValue(value)
    box.setKeyboardTracking(False)
    box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    box.setFixedWidth(width)
    return box


def _flow(*widgets) -> QWidget:
    """Put widgets on one line, packed left."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch(1)
    return holder


def build_field(kind: str, args: tuple) -> QWidget:
    """Turn one (kind, *args) spec into a single widget."""
    narrow = WIDTHS["field_narrow"]
    wide = WIDTHS["field"]

    if kind == "combo":
        combo = QComboBox()
        combo.addItems(list(args[0]))
        return combo

    if kind == "text":
        line = QLineEdit(str(args[0]))
        line.setReadOnly(True)
        return line

    if kind == "spin":
        value, decimals, suffix = args[0], args[1], args[2]
        box = _spin(value, decimals, wide)
        return _flow(box, QLabel(suffix)) if suffix else _flow(box)

    if kind == "range":
        low, high, decimals = args
        return _flow(_spin(low, decimals, narrow), QLabel("-"),
                     _spin(high, decimals, narrow))

    if kind == "check":
        box = QCheckBox(str(args[0]))
        box.setChecked(True)
        return box

    if kind == "checks":
        boxes = []
        for text in args[0]:
            box = QCheckBox(text)
            box.setChecked(True)
            boxes.append(box)
        return _flow(*boxes)

    if kind == "spins":
        # Several labelled numeric fields sharing one row, so a group does
        # not spend a whole line on each one.
        widgets = []
        for text, value, decimals, suffix in args[0]:
            widgets.append(QLabel(text))
            widgets.append(_spin(float(value), decimals, narrow))
            if suffix:
                widgets.append(QLabel(suffix))
        return _flow(*widgets)

    if kind == "checkspins":
        widgets = []
        for text, value in args[0]:
            box = QCheckBox(text)
            box.setChecked(True)
            widgets.append(box)
            widgets.append(_spin(float(value), 0, narrow))
        return _flow(*widgets)

    if kind == "buttons":
        return _flow(*[QPushButton(text) for text in args[0]])

    if kind == "radios":
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        for index, text in enumerate(args[0]):
            radio = QRadioButton(text)
            radio.setChecked(index == 0)
            column.addWidget(radio)
        return holder

    return QLabel(f"?? {kind}")


def fill_grid(grid: QGridLayout, fields, start_row: int = 0) -> int:
    """Lay a list of field tuples into a two-column grid. Returns next row."""
    row = start_row
    for spec in fields:
        label, kind, args = spec[0], spec[1], tuple(spec[2:])
        widget = build_field(kind, args)
        if label:
            tag = QLabel(label)
            tag.setFixedWidth(WIDTHS["label"])
            tag.setAlignment(Qt.AlignmentFlag.AlignRight
                             | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(tag, row, 0)
            grid.addWidget(widget, row, 1)
        else:
            grid.addWidget(widget, row, 0, 1, 2)
        row += 1
    return row


def make_group(title: str, fields, width: int | None = None,
               fixed: bool = True) -> QGroupBox:
    """Build a titled group of fields.

    `fixed=False` is used for anything that is a direct child of a splitter:
    a fixed width there would freeze the divider and you could not drag it.
    Those widgets get their size from QSplitter.setSizes() instead.
    """
    group = QGroupBox(title)
    grid = QGridLayout(group)
    grid.setContentsMargins(8, 6, 8, 8)
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(4)
    fill_grid(grid, fields)
    if width is not None:
        if fixed:
            group.setFixedWidth(width)
        else:
            group.setMinimumWidth(120)
    return group


def fill_ring_table(table: QTableWidget, set_height: bool = True) -> None:
    """Pour CALIBRATION_RINGS into a table.

    Works both on a table built here and on one that came out of a .ui file,
    which is why it sets the row count itself.  `set_height=False` leaves the
    height alone so a size chosen in Designer survives.
    """
    table.setRowCount(len(CALIBRATION_RINGS))
    table.setColumnCount(3)
    table.setHorizontalHeaderLabels(["#", "Q (A-1)", "fit"])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    for index, (q_value, use) in enumerate(CALIBRATION_RINGS):
        number = QTableWidgetItem(str(index + 1))
        q_item = QTableWidgetItem(f"{q_value:.5f}")
        fit = QTableWidgetItem("")
        fit.setFlags(fit.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        fit.setCheckState(Qt.CheckState.Checked if use
                          else Qt.CheckState.Unchecked)
        table.setItem(index, 0, number)
        table.setItem(index, 1, q_item)
        table.setItem(index, 2, fit)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    if set_height:
        row_height = table.verticalHeader().defaultSectionSize()
        table.setFixedHeight(
            row_height * (CALIBRATION_RING_ROWS_VISIBLE + 1) + 4)


def make_ring_table() -> QTableWidget:
    table = QTableWidget(0, 3)
    fill_ring_table(table)
    return table


def make_calibration_group() -> QGroupBox:
    group = QGroupBox("Calibration")
    column = QVBoxLayout(group)
    column.setContentsMargins(8, 6, 8, 8)
    column.setSpacing(5)

    top = QGridLayout()
    top.setHorizontalSpacing(6)
    top.setVerticalSpacing(4)
    fill_grid(top, CALIBRATION_FIELDS_TOP)
    column.addLayout(top)

    column.addWidget(make_ring_table())

    bottom = QGridLayout()
    bottom.setHorizontalSpacing(6)
    bottom.setVerticalSpacing(4)
    fill_grid(bottom, CALIBRATION_FIELDS_BOTTOM)
    column.addLayout(bottom)

    status = QLabel(CALIBRATION_STATUS)
    status.setWordWrap(True)
    status.setStyleSheet("color:#5a6068; font-size:11px;")
    column.addWidget(status)
    column.addStretch(1)

    group.setMinimumWidth(120)   # splitter child -- see make_group()
    return group


def make_conversion_widget() -> QWidget:
    holder = QWidget()
    outer = QVBoxLayout(holder)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(6)

    title = QLabel("Conversion")
    title.setStyleSheet("font-weight:600;")
    outer.addWidget(title)

    columns = QHBoxLayout()
    columns.setSpacing(6)
    column_layouts = []
    for _ in range(2):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        box.setFixedWidth(WIDTHS["conv_column"])
        columns.addWidget(box)
        column_layouts.append(layout)
    columns.addStretch(1)
    outer.addLayout(columns)

    for title_text, column_index, fields in CONVERSION_SECTIONS:
        index = 0 if column_index < 1 else 1
        group = make_group(title_text, fields, WIDTHS["conv_column"])
        column_layouts[index].addWidget(group)

    for layout in column_layouts:
        layout.addStretch(1)
    return holder


def make_browser() -> QWidget:
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(6, 6, 6, 6)
    column.setSpacing(4)
    column.addWidget(QLabel("Browser"))
    column.addWidget(QLineEdit("D:/data/2026-10/sample_A"))
    folders = QListWidget()
    folders.addItems(["SAXS", "WAXS", "PE"])
    folders.setFixedHeight(66)
    column.addWidget(folders)
    files = QListWidget()
    files.addItems([f"AgBeh_0p5s_{n:03d}.tif" for n in range(1, 30)])
    column.addWidget(files, 1)
    column.addWidget(QComboBox())
    holder.setMinimumWidth(120)   # splitter child -- see make_group()
    return holder


def make_display() -> QWidget:
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(6, 6, 6, 6)
    column.setSpacing(4)
    column.addWidget(QLabel("Display"))
    for fields in (
        [("Scale", "combo", ["log", "linear", "sqrt"]),
         ("Cmap", "combo", ["viridis", "jet", "gray"])],
        [("Min", "spin", 0.0, 2, ""), ("Max", "spin", 5.0, 2, "")],
        [("X", "range", 1.0, 3108.0, 0), ("Y", "range", 1.0, 3262.0, 0)],
    ):
        group = QGroupBox()
        grid = QGridLayout(group)
        grid.setContentsMargins(6, 6, 6, 6)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(3)
        fill_grid(grid, fields)
        column.addWidget(group)
    column.addStretch(1)
    holder.setMinimumWidth(110)   # splitter child -- see make_group()
    return holder


def make_image() -> QWidget:
    frame = QFrame()
    frame.setFrameShape(QFrame.Shape.StyledPanel)
    frame.setStyleSheet("background:#20242b;")
    layout = QVBoxLayout(frame)
    caption = QLabel("AgBeh_0p5s_001.tif")
    caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
    caption.setStyleSheet("color:#c8ccd2;")
    layout.addWidget(caption)
    body = QLabel("image")
    body.setAlignment(Qt.AlignmentFlag.AlignCenter)
    body.setStyleSheet("color:#4d555f; font-size:28px;")
    layout.addWidget(body, 1)
    frame.setSizePolicy(QSizePolicy.Policy.Expanding,
                        QSizePolicy.Policy.Expanding)
    return frame


class Prototype(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("pySAXSproc layout prototype")

        bar = QToolBar()
        bar.setMovable(False)
        self.addToolBar(bar)
        for text in TOOLBAR_TOGGLES:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setChecked(text == TOOLBAR_TOGGLES[0])
            bar.addWidget(button)
        bar.addSeparator()
        self._panel_buttons = []
        for text in TOOLBAR_PANELS:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setChecked(SHOW_PANEL_AT_START)
            button.toggled.connect(self._sync_panel)
            bar.addWidget(button)
            self._panel_buttons.append(button)
        bar.addSeparator()
        report = QPushButton("Print widths")
        report.clicked.connect(self._print_widths)
        bar.addWidget(report)

        self.panel = self._make_panel()
        self.panel.setVisible(SHOW_PANEL_AT_START)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(make_browser())
        self.splitter.addWidget(make_image())
        self.splitter.addWidget(make_display())
        self.splitter.addWidget(self.panel)
        self.splitter.setStretchFactor(1, 1)
        self.setCentralWidget(self.splitter)
        self.statusBar().showMessage("x 1433  y 203   I = 10421")
        self.resize(WIDTHS["window"], WIDTHS["window_height"])

    def _make_panel(self) -> QWidget:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(6, 6, 6, 6)
        column.setSpacing(6)

        self.top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.top_splitter.setChildrenCollapsible(False)
        geometry = load_ui_group("geometry")
        if geometry is None:
            geometry = make_group("Geometry", GEOMETRY_FIELDS,
                                  WIDTHS["geometry"], fixed=False)
        geometry.setMinimumWidth(120)   # splitter child -- see make_group()
        self.top_splitter.addWidget(geometry)

        calibration = load_ui_group("calibration")
        if calibration is None:
            calibration = make_calibration_group()
        else:
            # The .ui file declares the ring table but has no rows in it, so
            # the sample data still comes from CALIBRATION_RINGS.  Height is
            # left to Designer in this case.
            table = calibration.findChild(QTableWidget, "tblRings")
            if table is not None:
                fill_ring_table(table, set_height=False)
            else:
                print("[ui] calibration.ui has no table named tblRings")
        calibration.setMinimumWidth(120)
        self.top_splitter.addWidget(calibration)
        column.addWidget(self.top_splitter)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        conversion = load_ui_group("conversion")
        if conversion is None:
            conversion = make_conversion_widget()
        if conversion.layout() is None:
            # conversion.ui is free-form: the group boxes sit at absolute
            # positions, so the widget has to keep the size it was drawn at
            # and let the scroll area scroll, rather than being stretched to
            # the viewport (which would clip whatever falls outside).
            scroll.setWidgetResizable(False)
        scroll.setWidget(conversion)
        column.addWidget(scroll, 1)

        for row in PROCESS_BUTTONS:
            line = QHBoxLayout()
            line.setSpacing(4)
            for text in row:
                line.addWidget(QPushButton(text))
            line.addStretch(1)
            column.addLayout(line)

        holder.setMinimumWidth(2 * WIDTHS["conv_column"] + 35)
        return holder

    def showEvent(self, event) -> None:   # noqa: N802  (Qt naming)
        super().showEvent(event)
        # Splitter sizes only stick once the widgets have a real geometry,
        # so apply them again on first show rather than only in __init__.
        self._apply_widths()

    def _apply_widths(self) -> None:
        image = (WIDTHS["window"] - WIDTHS["browser"] - WIDTHS["display"]
                 - WIDTHS["panel"])
        self.splitter.setSizes([WIDTHS["browser"], max(image, 200),
                                WIDTHS["display"], WIDTHS["panel"]])
        self.top_splitter.setSizes([WIDTHS["geometry"],
                                    WIDTHS["calibration"]])

    def _sync_panel(self) -> None:
        self.panel.setVisible(any(b.isChecked() for b in self._panel_buttons))

    def _print_widths(self) -> None:
        browser, image, display, panel = self.splitter.sizes()
        geometry, calibration = self.top_splitter.sizes()
        print("")
        print("# paste into WIDTHS")
        print(f'    "window": {self.width()},')
        print(f'    "window_height": {self.height()},')
        print(f'    "browser": {browser},')
        print(f'    "display": {display},')
        print(f'    "panel": {panel},')
        print(f'    "geometry": {geometry},')
        print(f'    "calibration": {calibration},')
        print(f"# image column is currently {image} px")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(BUTTON_STYLE)
    window = Prototype()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
