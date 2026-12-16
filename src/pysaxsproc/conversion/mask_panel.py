"""The Mask tab -- draw, threshold and edit the detector mask.

Replaces MATLAB's ``maskmaker`` (and qCalibration's one-polygon "arbitrary
mask").  The mask edited here *is* the session mask: the Viewer shows it, the
Calibration tab skips its pixels, and the 2D→1D tab uses it.

Workflow, as in maskmaker: build a *selection* -- a sub-mask -- with a
polygon, circle, rectangle, an intensity threshold or a mask file, then
**Add to mask** (selected pixels become bad) or **Remove from mask** (good
again).  Nothing changes the mask until one of those is pressed; a loaded
mask file in particular is only a selection until it is added, as in
maskmaker.  Undo steps back through mask edits.

Mouse, with a tool chosen (tool buttons are blue while active; click again
to go back to pan/zoom):

* Polygon -- click each corner; double-click (or *Close polygon*) to finish.
  Corners may be clicked outside the image: they are moved to the nearest
  point on the image edge, so a polygon can run along a detector edge.
* Circle -- click the centre, then a point on the edge.
* Rectangle -- click two opposite corners (outside clicks snap to the edge).

With no tool chosen the image pans/zooms as in the other tabs.  All maths is
in :mod:`pysaxsproc.conversion.masks`.
"""

from __future__ import annotations

import os
import traceback

import numpy as np

from ..io import read_mask
from ..model import EVENT_FRAME_CHANGED, EVENT_IMAGE_LOADED, EVENT_MASK_CHANGED
from ..model.session import Session
from ..viewer.canvas import ImageCanvas
from ..viewer.qtcompat import QtCore, QtWidgets
from ..viewer.scaling import SCALINGS
from . import masks

#: How many mask edits Undo remembers (each is a full detector-sized copy).
UNDO_DEPTH = 20

# Colours chosen to be absent from the jet colormap: a red tint vanished into
# the red/yellow centre of a SAXS pattern, and a yellow selection with it.
MASKED_RGBA = (255, 0, 255, 160)     # translucent magenta over masked pixels
SELECTED_RGBA = (255, 255, 255, 170)  # translucent white over the selection
TOOL_STYLE = dict(color="white", linewidth=1.2, linestyle="-", marker="o", markersize=3)

#: Toggle buttons: white when off, blue when on.  (Plain radio buttons drew
#: every option blue on some Windows styles, so "selected" was unreadable.)
TOGGLE_STYLE = (
    "QPushButton { background: white; color: #0047b3; font-weight: bold;"
    " border: 1px solid #9a9a9a;"
    " border-radius: 3px; padding: 3px 8px; }"
    "QPushButton:hover { border-color: #2a6fdb; }"
    "QPushButton:checked { background: #2a6fdb; color: white; border-color: #1d4fa0; }"
)

#: Tools whose clicks may land outside the image (then snapped to the edge).
EDGE_SNAPPING_TOOLS = ("polygon", "rectangle")

TOOL_HINTS = {
    "none": "No tool: the mouse pans and zooms. Choose a tool, or use a threshold.",
    "polygon": "Click the corners (outside the image snaps to the edge); "
               "double-click or Close polygon to finish.",
    "circle": "Click the centre, then a point on the edge.",
    "rectangle": "Click one corner, then the opposite corner (outside snaps to the edge).",
}


class MaskPanel(QtWidgets.QWidget):
    status_message = QtCore.pyqtSignal(str)

    def __init__(self, session: Session, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._selection: np.ndarray | None = None
        self._undo: list[np.ndarray | None] = []
        self._tool = "none"
        self._points: list[tuple[float, float]] = []
        self._image_dirty = True
        self._shown_shape: tuple[int, int] | None = None
        self._own_change = False
        self._show_mask = True
        self._syncing_limits = False

        self.canvas = ImageCanvas()
        self.canvas.cursor_moved.connect(self.status_message)
        self.canvas.pixel_clicked.connect(self._on_click)
        self.canvas.pixel_double_clicked.connect(self._on_double_click)
        self.canvas.mouse_moved.connect(self._on_move)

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
        self._update_summary()

    # -- construction ------------------------------------------------------

    def _button(self, text: str, handler, tooltip: str = "") -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.clicked.connect(handler)
        if tooltip:
            button.setToolTip(tooltip)
        return button

    @staticmethod
    def _row(*widgets) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        box = QtWidgets.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        for widget in widgets:
            box.addWidget(widget)
        return container

    def _build_controls(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)

        # Mask -------------------------------------------------------------
        mask_group = QtWidgets.QGroupBox("Mask")
        mask_layout = QtWidgets.QVBoxLayout(mask_group)
        self._summary_label = QtWidgets.QLabel()
        self._summary_label.setWordWrap(True)
        # A word-wrapped label in a scroll area is given one line's height and
        # clips the rest (Qt height-for-width); reserve room for three.
        self._summary_label.setMinimumHeight(
            3 * self._summary_label.fontMetrics().lineSpacing() + 4)
        self._summary_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop
                                         | QtCore.Qt.AlignmentFlag.AlignLeft)
        mask_layout.addWidget(self._summary_label)
        mask_layout.addWidget(self._row(
            self._button("New", self.new_mask, "Start from an empty mask (all pixels good)"),
            self._button("Load…", self._on_load,
                         "Load a mask file as a selection (its masked pixels). It changes "
                         "nothing until you press Add to mask."),
            self._button("Save…", self._on_save, "Save as a 1-bit BMP (non-zero = good)"),
        ))
        mask_layout.addWidget(self._button("Invert mask", self.invert_mask))
        self._undo_button = self._button("Undo", self.undo)
        self._undo_button.setEnabled(False)
        mask_layout.addWidget(self._undo_button)
        layout.addWidget(mask_group)

        # Select -----------------------------------------------------------
        select_group = QtWidgets.QGroupBox("Select")
        select_layout = QtWidgets.QVBoxLayout(select_group)
        # Toggle buttons, none pressed at start (= pan/zoom).  Exclusive by
        # hand rather than with QButtonGroup, which cannot be un-pressed --
        # clicking the active tool again must return to pan/zoom.
        self._tool_buttons: dict[str, QtWidgets.QPushButton] = {}
        for key, label in (("polygon", "Polygon"), ("circle", "Circle"),
                           ("rectangle", "Rectangle")):
            button = QtWidgets.QPushButton(label)
            button.setCheckable(True)
            button.setStyleSheet(TOGGLE_STYLE)
            button.clicked.connect(lambda checked, k=key: self.set_tool(k if checked else "none"))
            self._tool_buttons[key] = button
        select_layout.addWidget(self._row(*self._tool_buttons.values()))
        self._hint_label = QtWidgets.QLabel(TOOL_HINTS["none"])
        self._hint_label.setWordWrap(True)
        select_layout.addWidget(self._hint_label)
        self._close_button = self._button("Close polygon", self.close_polygon)
        self._close_button.setEnabled(False)
        select_layout.addWidget(self._close_button)

        threshold = QtWidgets.QGridLayout()
        self._below_check = QtWidgets.QCheckBox("Counts below")
        self._below_check.setChecked(True)
        self._below_spin = QtWidgets.QDoubleSpinBox()
        self._below_spin.setRange(-1e12, 1e12)
        self._below_spin.setDecimals(2)
        self._below_spin.setValue(0.0)
        self._below_spin.setToolTip("Selects pixels strictly below this. 0 picks negative "
                                    "(flagged) pixels; 1 also picks zeros.")
        self._above_check = QtWidgets.QCheckBox("Counts above")
        self._above_spin = QtWidgets.QDoubleSpinBox()
        self._above_spin.setRange(-1e12, 1e12)
        self._above_spin.setDecimals(0)
        self._above_spin.setValue(1e6)
        threshold.addWidget(self._below_check, 0, 0)
        threshold.addWidget(self._below_spin, 0, 1)
        threshold.addWidget(self._above_check, 1, 0)
        threshold.addWidget(self._above_spin, 1, 1)
        select_layout.addLayout(threshold)
        select_layout.addWidget(self._button(
            "Select by threshold", self.select_threshold,
            "Select pixels of the current image outside the count range "
            "(adds to the current selection)"))
        select_layout.addWidget(self._button("Clear selection", self.clear_selection))
        layout.addWidget(select_group)

        # Apply ------------------------------------------------------------
        apply_group = QtWidgets.QGroupBox("Apply the selection")
        apply_layout = QtWidgets.QVBoxLayout(apply_group)
        apply_layout.addWidget(self._row(
            self._button("Add to mask", lambda: self.apply_selection(masked=True),
                         "The selected pixels become masked (bad)"),
            self._button("Remove from mask", lambda: self.apply_selection(masked=False),
                         "The selected pixels become good again"),
        ))
        apply_layout.addWidget(self._button("Invert selection", self.invert_selection))
        layout.addWidget(apply_group)

        # Display ----------------------------------------------------------
        display_group = QtWidgets.QGroupBox("Display")
        display_form = QtWidgets.QFormLayout(display_group)
        # maskmaker's "Show mask" / "Show image": the mask on top of the
        # image (magenta), or the plain image.
        self._show_mask_button = QtWidgets.QPushButton("Show mask")
        self._show_mask_button.setToolTip("The mask on top of the image (masked = magenta)")
        self._show_image_button = QtWidgets.QPushButton("Show image")
        self._show_image_button.setToolTip("The image alone; the mask is hidden, not removed")
        for button in (self._show_mask_button, self._show_image_button):
            button.setCheckable(True)
            button.setStyleSheet(TOGGLE_STYLE)
        self._show_mask_button.setChecked(True)
        self._show_mask_button.clicked.connect(lambda: self.set_show_mask(True))
        self._show_image_button.clicked.connect(lambda: self.set_show_mask(False))
        display_form.addRow(self._row(self._show_mask_button, self._show_image_button))
        self._scaling_box = QtWidgets.QComboBox()
        self._scaling_box.addItems(SCALINGS)
        self._scaling_box.setCurrentText(self.canvas.scaling)
        self._scaling_box.currentTextChanged.connect(self._on_scaling_changed)
        display_form.addRow("Scale", self._scaling_box)
        self._low_spin = QtWidgets.QDoubleSpinBox()
        self._high_spin = QtWidgets.QDoubleSpinBox()
        for spin in (self._low_spin, self._high_spin):
            spin.setRange(-1e12, 1e12)
            spin.setDecimals(3)
            spin.setSingleStep(0.1)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._on_limits_edited)
        display_form.addRow("Min / Max", self._row(self._low_spin, self._high_spin))
        display_form.addRow(self._button(
            "Auto scale", self._on_autoscale, "Fit Min/Max to the image (1st–99.5th percentile)"))
        layout.addWidget(display_group)

        layout.addStretch(1)
        return panel

    # -- display -----------------------------------------------------------

    def set_show_mask(self, show: bool) -> None:
        """Show the mask on the image (True) or the image alone (False)."""
        self._show_mask = show
        self._show_mask_button.setChecked(show)
        self._show_image_button.setChecked(not show)
        self._draw_overlays()

    def _sync_limit_spins(self) -> None:
        low, high = self.canvas.limits
        self._syncing_limits = True
        try:
            self._low_spin.setValue(low)
            self._high_spin.setValue(high)
        finally:
            self._syncing_limits = False

    def _on_limits_edited(self, _value=None) -> None:
        if not self._syncing_limits:
            self.canvas.set_limits(self._low_spin.value(), self._high_spin.value())

    def _on_autoscale(self) -> None:
        self.canvas.autoscale()
        self._sync_limit_spins()

    def _on_scaling_changed(self, scaling: str) -> None:
        self.canvas.set_scaling(scaling, rescale=True)   # old limits are in old units
        self._sync_limit_spins()

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        """Move a point outside the image to the nearest point on its edge.

        The edge is the outer boundary of the edge pixels (−0.5 and n − 0.5
        in pixel-centre coordinates), so a polygon corner snapped there still
        includes the whole edge row or column.
        """
        shape = self._shape()
        if shape is None:
            return x, y
        rows, columns = shape
        return (min(max(x, -0.5), columns - 0.5), min(max(y, -0.5), rows - 0.5))

    # -- state helpers -----------------------------------------------------

    def _shape(self) -> tuple[int, int] | None:
        image = self._session.image
        return tuple(image.frame_shape) if image is not None else None

    def _frame(self) -> np.ndarray | None:
        """The raw frame -- not the masked one the Viewer shows."""
        image = self._session.image
        return image.frame(self._session.frame_index) if image is not None else None

    def current_mask(self) -> np.ndarray | None:
        """The session mask if it fits the image, else None."""
        mask, shape = self._session.mask, self._shape()
        if mask is None or shape is None or mask.shape != shape:
            return None
        return mask

    def _editable_mask(self) -> np.ndarray | None:
        shape = self._shape()
        if shape is None:
            self.status_message.emit("Load an image in the Viewer first.")
            return None
        mask = self.current_mask()
        return masks.empty_mask(shape) if mask is None else mask

    def _set_mask(self, mask: np.ndarray | None, message: str = "") -> None:
        """Install a new session mask, remembering the old one for Undo."""
        self._undo.append(self._session.mask)
        del self._undo[:-UNDO_DEPTH]
        self._undo_button.setEnabled(True)
        self._session.mask = mask
        self._own_change = True
        try:
            self._session.notify(EVENT_MASK_CHANGED)
        finally:
            self._own_change = False
        self._update_summary()
        self._draw_overlays()
        if message:
            self.status_message.emit(message)

    def _update_summary(self) -> None:
        shape = self._shape()
        if shape is None:
            text = "No image loaded."
        elif self._session.mask is not None and self._session.mask.shape != shape:
            m = self._session.mask.shape
            text = (f"<b>The mask ({m[1]} × {m[0]}) does not fit this image "
                    f"({shape[1]} × {shape[0]}).</b> Load another or start a New one.")
        else:
            text = masks.mask_summary(self.current_mask())
        if self._selection is not None:
            text += (f"<br>Selection: {int(self._selection.sum()):,} pixels "
                     "<i>— not applied until Add to mask</i>")
        self._summary_label.setText(text)

    # -- mask operations ---------------------------------------------------

    def new_mask(self) -> None:
        shape = self._shape()
        if shape is None:
            self.status_message.emit("Load an image in the Viewer first.")
            return
        self._set_mask(masks.empty_mask(shape), "New mask: all pixels good.")

    def invert_mask(self) -> None:
        mask = self._editable_mask()
        if mask is not None:
            self._set_mask((mask <= 0).astype(np.float64), "Mask inverted.")

    def undo(self) -> None:
        if not self._undo:
            return
        self._session.mask = self._undo.pop()
        self._undo_button.setEnabled(bool(self._undo))
        self._own_change = True
        try:
            self._session.notify(EVENT_MASK_CHANGED)
        finally:
            self._own_change = False
        self._update_summary()
        self._draw_overlays()

    def apply_selection(self, *, masked: bool) -> None:
        if self._selection is None or not self._selection.any():
            self.status_message.emit("Nothing selected.")
            return
        mask = self._editable_mask()
        if mask is None:
            return
        count = int(self._selection.sum())
        self._set_mask(masks.apply_selection(mask, self._selection, masked=masked),
                       f"{'Masked' if masked else 'Unmasked'} {count:,} pixels.")
        self.clear_selection()

    def _ask_mask_file(self, title: str) -> np.ndarray | None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, title, self._start_folder(),
            "Mask images (*.bmp *.tif *.tiff *.png);;All files (*)")
        if not path:
            return None
        try:
            mask = read_mask(path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QtWidgets.QMessageBox.critical(self, "Could not read mask", str(exc))
            return None
        shape = self._shape()
        if shape is not None and mask.shape != shape:
            QtWidgets.QMessageBox.warning(
                self, "Mask does not fit",
                f"The mask is {mask.shape[1]} × {mask.shape[0]} px but the image is "
                f"{shape[1]} × {shape[0]} px.")
            return None
        return mask

    def _start_folder(self) -> str:
        return self._session.start_directory()

    def _on_load(self) -> None:
        mask = self._ask_mask_file("Load mask as a selection")
        if mask is not None:
            self.load_mask_as_selection(mask)

    def load_mask_as_selection(self, mask: np.ndarray) -> None:
        """Select the pixels a mask file masks -- maskmaker's ``loadmask``.

        The mask itself is untouched until Add to mask (which then masks
        those pixels too -- the same as combineMask) or Remove from mask.
        """
        selection = mask <= 0
        self._add_selection(selection)
        self.status_message.emit(
            f"Loaded as a selection: {int(selection.sum()):,} pixels. "
            "Press Add to mask to apply it.")

    def _on_save(self) -> None:
        mask = self.current_mask()
        if mask is None:
            self.status_message.emit("There is no mask to save.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save mask", os.path.join(self._start_folder(), "mask.bmp"),
            "BMP (*.bmp);;TIFF (*.tif);;PNG (*.png)")
        if not path:
            return
        try:
            masks.write_mask(path, mask)
        except Exception as exc:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Could not save mask",
                                           f"{exc}\n\n{traceback.format_exc()}")
            return
        self.status_message.emit(f"Mask saved to {path}")

    # -- selection ---------------------------------------------------------

    def _add_selection(self, selection: np.ndarray) -> None:
        """Selections accumulate until applied or cleared."""
        self._selection = selection if self._selection is None else (self._selection | selection)
        self._update_summary()
        self._draw_overlays()

    def clear_selection(self) -> None:
        self._selection = None
        self._points = []
        self._close_button.setEnabled(False)
        self.canvas.set_overlay("tool", [])
        self._update_summary()
        self._draw_overlays()

    def invert_selection(self) -> None:
        shape = self._shape()
        if shape is None:
            return
        base = np.zeros(shape, dtype=bool) if self._selection is None else self._selection
        self._selection = ~base
        self._update_summary()
        self._draw_overlays()

    def select_threshold(self) -> None:
        frame = self._frame()
        if frame is None:
            self.status_message.emit("Load an image in the Viewer first.")
            return
        below = self._below_spin.value() if self._below_check.isChecked() else None
        above = self._above_spin.value() if self._above_check.isChecked() else None
        selection = masks.threshold_selection(frame, below, above)
        self._add_selection(selection)
        self.status_message.emit(f"Threshold selected {int(selection.sum()):,} pixels.")

    def set_tool(self, tool: str) -> None:
        """Choose a tool ("none", "polygon", "circle", "rectangle")."""
        self._tool = tool
        for key, button in self._tool_buttons.items():
            button.setChecked(key == tool)
        self._points = []
        self._close_button.setEnabled(False)
        self._hint_label.setText(TOOL_HINTS[tool])
        self.canvas.clicks_outside_axes = tool in EDGE_SNAPPING_TOOLS
        self.canvas.set_overlay("tool", [])

    def _on_click(self, x: float, y: float) -> None:
        shape = self._shape()
        if self._tool == "none" or shape is None:
            return
        if self._tool in EDGE_SNAPPING_TOOLS:
            x, y = self._clamp(x, y)
        self._points.append((x, y))
        if self._tool == "polygon":
            self._close_button.setEnabled(len(self._points) >= 3)
            self._draw_tool()
        elif len(self._points) == 2:
            (x0, y0), (x1, y1) = self._points
            if self._tool == "circle":
                selection = masks.circle_selection(shape, x0, y0, float(np.hypot(x1 - x0, y1 - y0)))
            else:
                selection = masks.rectangle_selection(shape, x0, y0, x1, y1)
            self._points = []
            self.canvas.set_overlay("tool", [])
            self._add_selection(selection)
        else:
            self._draw_tool()

    def _on_double_click(self, x: float, y: float) -> None:
        if self._tool == "polygon":
            self.close_polygon()

    def close_polygon(self) -> None:
        shape = self._shape()
        if self._tool != "polygon" or shape is None or len(self._points) < 3:
            return
        selection = masks.polygon_selection(shape, self._points)
        self._points = []
        self._close_button.setEnabled(False)
        self.canvas.set_overlay("tool", [])
        self._add_selection(selection)

    def _on_move(self, x: float, y: float) -> None:
        if self._tool in EDGE_SNAPPING_TOOLS:
            x, y = self._clamp(x, y)
        if self._tool in ("circle", "rectangle") and len(self._points) == 1:
            self._draw_tool(preview=(x, y))
        elif self._tool == "polygon" and self._points:
            self._draw_tool(preview=(x, y))

    def _draw_tool(self, preview: tuple[float, float] | None = None) -> None:
        points = list(self._points)
        if not points:
            self.canvas.set_overlay("tool", [])
            return
        if self._tool == "polygon":
            path = points + ([preview] if preview else [])
            xs, ys = zip(*path)
        elif self._tool == "circle" and preview:
            (x0, y0), radius = points[0], float(np.hypot(preview[0] - points[0][0],
                                                         preview[1] - points[0][1]))
            theta = np.linspace(0, 2 * np.pi, 100)
            xs, ys = x0 + radius * np.cos(theta), y0 + radius * np.sin(theta)
        elif self._tool == "rectangle" and preview:
            (x0, y0), (x1, y1) = points[0], preview
            xs, ys = [x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0]
        else:
            xs, ys = [points[0][0]], [points[0][1]]
        self.canvas.set_overlay("tool", [dict(x=list(xs), y=list(ys), **TOOL_STYLE)])

    # -- drawing -----------------------------------------------------------

    def _draw_overlays(self) -> None:
        shape = self._shape()
        if shape is None or self._shown_shape != shape:
            self.canvas.set_image_overlay("mask", None)
            return
        rgba = np.zeros((*shape, 4), dtype=np.uint8)
        mask = self.current_mask()
        if mask is not None and self._show_mask:
            rgba[mask <= 0] = MASKED_RGBA
        if self._selection is not None and self._selection.shape == shape:
            rgba[self._selection] = SELECTED_RGBA
        self.canvas.set_image_overlay("mask", rgba if rgba[..., 3].any() else None)

    def _refresh_image(self) -> None:
        frame = self._frame()
        shape = None if frame is None else frame.shape
        same = shape is not None and shape == self._shown_shape
        # Colour limits are kept across images, as in the Viewer: the page
        # opens on log 0-5 (DEFAULT_LIMITS) and keeps whatever Min/Max the
        # user sets; Auto scale is a one-off fit.  Only the view resets.
        self.canvas.set_image(frame, keep_view=same, keep_limits=True)
        if frame is not None and not same:
            self.canvas.reset_view()
            self._selection = None
            self._points = []
        self._shown_shape = shape
        self._image_dirty = False
        image = self._session.image
        self.canvas.set_title(image.name if image is not None else "")
        self._sync_limit_spins()
        self._update_summary()
        self._draw_overlays()
        self._draw_tool()

    def _on_session_event(self, event: str) -> None:
        if event in (EVENT_IMAGE_LOADED, EVENT_FRAME_CHANGED):
            self._image_dirty = True
            if self.isVisible():
                self._refresh_image()
            else:
                self._update_summary()
        elif event == EVENT_MASK_CHANGED and not self._own_change:
            # Loaded elsewhere (Viewer, setup file): its history is not ours.
            self._update_summary()
            self._draw_overlays()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._image_dirty:
            self._refresh_image()
