"""Matplotlib-backed 2-D detector image canvas."""

from __future__ import annotations

import numpy as np

from .interaction import PAN_STEP, ZOOM_STEP, is_drag, ordered_span, pan_view, shift_limits, zoom_limits, zoom_view
from .qtcompat import (
    Figure,
    FigureCanvasQTAgg,
    NavigationToolbar2QT,
    QtCore,
    QtWidgets,
    Rectangle,
)
from .scaling import (
    DEFAULT_LIMITS,
    DEFAULT_SCALING,
    apply_scaling,
    auto_limits,
    format_pixel_readout,
)


#: Shown in the canvas's view bar and its tooltip.
VIEW_HELP = (
    "Wheel: zoom about the cursor (zooming out stops at the full image)\n"
    "Left-drag: zoom to a box   ·   Right-drag or middle-drag: pan\n"
    "Middle-click: full image\n"
    "Keys (click the image first): + / - zoom, F or Home: full image,\n"
    "arrow keys: pan, Backspace: previous view, Esc: leave the toolbar's zoom/pan mode"
)


class _Toolbar(NavigationToolbar2QT):
    """matplotlib's toolbar, with Home meaning "the full image".

    matplotlib's Home returns to the first view it recorded, which can be an
    earlier image's or the empty axes'; the canvas knows the image size.

    The (x, y) readout is not shown inside the toolbar (``coordinates=False``)
    but in the canvas's own label at the right end of the bar: inside the
    toolbar its width changes with every mouse move, and the Full / + / - /
    Back buttons beside it jumped left and right."""

    def __init__(self, canvas, parent, owner) -> None:
        self._owner = owner
        super().__init__(canvas, parent, coordinates=False)

    def set_message(self, s) -> None:  # noqa: D401 - matplotlib API
        label = getattr(self._owner, "coordinates_label", None)
        if label is not None:
            # matplotlib puts the pixel value on a second line; one line
            # keeps the bar from growing taller.
            label.setText(s.replace("\n", "   "))

    def home(self, *args) -> None:  # noqa: D401 - matplotlib API
        self._owner.show_full()


class ImageCanvas(QtWidgets.QWidget):
    """Displays one 2-D frame with a colourbar, zoom/pan and pixel readout.

    Orientation: drawn with ``origin="lower"`` because the loader already
    stored the image flipped, exactly as MATLAB does (see
    :mod:`pysaxsproc.io.loader`).  Changing either half of that pair without
    the other silently flips every beam centre, so don't.
    """

    #: Emitted with the status-bar string as the cursor moves over the image.
    cursor_moved = QtCore.pyqtSignal(str)

    #: Emitted with (x, y) in 0-based array coordinates when the image is
    #: clicked.  The calibration panel uses this to pick a beam centre.
    pixel_clicked = QtCore.pyqtSignal(float, float)

    #: Emitted with (x_min, x_max, y_min, y_max) in 0-based data coordinates
    #: whenever the visible region changes -- zoom, pan, or a programmatic
    #: view change.  Drives the viewer's editable X/Y range fields.
    view_changed = QtCore.pyqtSignal(float, float, float, float)

    #: (x, y), 0-based, on a left double-click.  The second click of a
    #: double-click is swallowed (no pixel_clicked, no zoom), so a polygon
    #: tool can use double-click to close the shape.
    pixel_double_clicked = QtCore.pyqtSignal(float, float)

    #: (x, y), 0-based, whenever the pointer moves over the image -- for
    #: live previews of circle and rectangle tools.
    mouse_moved = QtCore.pyqtSignal(float, float)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)

        self._figure = Figure(figsize=(6, 6), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._axes = self._figure.add_subplot(111)
        self._axes.set_facecolor("#101010")
        self._image_artist = None
        self._colorbar = None

        self._raw: np.ndarray | None = None
        self._scaling = DEFAULT_SCALING
        self._colormap = "jet"
        # Seeded, not None: the viewer opens on fixed log limits rather than
        # autoscaling the first image.  See DEFAULT_LIMITS for why.
        self._limits: tuple[float, float] | None = DEFAULT_LIMITS
        # Named overlay layers ("beam", "rings", "peaks" ...), so one layer
        # can be redrawn without touching the others.
        self._overlays: dict[str, list] = {}
        self._title = ""
        self._q_lookup = None
        #: viewer.qaxes.QAxes while q_y / q_z axes are shown, else None.
        self._q_axes = None
        self._secondary_axes: list = []
        #: When set, left clicks (and pointer moves) outside the image axes --
        #: on the margins, the colourbar -- are reported too, in the image's
        #: data coordinates, which then lie outside the image.  Off by
        #: default: normally a click that slips off the image picks nothing.
        #: The Mask tab turns it on for its polygon and rectangle tools.
        self.clicks_outside_axes = False

        # Mouse state.  Both are None unless a button is currently held.
        self._pan: tuple[float, float, tuple, tuple] | None = None
        self._pan_button: int | None = None
        self._pan_moved = False
        self._press: tuple[float, float] | None = None
        self._rubber_band = None
        #: Earlier views, for Back (most recent last).
        self._view_history: list[tuple[float, float, float, float]] = []

        #: The toolbar's (x, y) readout, top right (see _Toolbar).
        self.coordinates_label = QtWidgets.QLabel()
        self.coordinates_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        # Ignored: a long readout is clipped instead of widening the page.
        self.coordinates_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self.toolbar = _Toolbar(self._canvas, self, self)
        # Keys reach the canvas once it is clicked (or tabbed to).
        self._canvas.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self._canvas.setToolTip(VIEW_HELP)

        bar = QtWidgets.QWidget()
        bar_layout = QtWidgets.QHBoxLayout(bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(2)
        bar_layout.addWidget(self.toolbar)
        bar_layout.addWidget(self._view_buttons())
        bar_layout.addWidget(self.coordinates_label, 1)

        bar.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(bar)
        layout.addWidget(self._canvas, 1)

        self._connect_view_callbacks()
        self._canvas.mpl_connect("motion_notify_event", self._on_motion)
        self._canvas.mpl_connect("button_press_event", self._on_press)
        self._canvas.mpl_connect("button_release_event", self._on_release)
        self._canvas.mpl_connect("scroll_event", self._on_scroll)
        self._canvas.mpl_connect("key_press_event", self._on_key)

    def _view_buttons(self) -> QtWidgets.QWidget:
        """Full image / zoom in / zoom out / back, beside matplotlib's toolbar."""
        box = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(box)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.setSpacing(2)

        def tool(text, tooltip, handler):
            button = QtWidgets.QToolButton()
            button.setText(text)
            button.setToolTip(tooltip)
            button.setAutoRaise(False)
            button.clicked.connect(handler)
            layout.addWidget(button)
            return button

        self.full_button = tool("Full", "Show the full image (F, Home, middle-click)", self.show_full)
        self.zoom_in_button = tool("＋", "Zoom in (+, or the mouse wheel)", self.zoom_in)
        self.zoom_out_button = tool("－", "Zoom out (-, or the mouse wheel); stops at the full image",
                                    self.zoom_out)
        self.back_button = tool("Back", "The previous view (Backspace)", self.back_view)
        help_label = QtWidgets.QLabel(" ⓘ")
        help_label.setToolTip(VIEW_HELP)
        layout.addWidget(help_label)
        return box

    # -- view: zoom, pan, full image, back ------------------------------------

    def _leave_toolbar_mode(self) -> None:
        """Switch off the toolbar's zoom / pan mode if it is on -- while it is,
        our clicks (picking, mask tools) are ignored."""
        mode = str(getattr(self.toolbar, "mode", ""))
        # Pan first: matplotlib calls its pan mode "pan/zoom".
        if "pan" in mode:
            self.toolbar.pan()
        elif "zoom" in mode:
            self.toolbar.zoom()

    def _remember_view(self) -> None:
        if self._raw is None:
            return
        view = self.view
        if not self._view_history or self._view_history[-1] != view:
            self._view_history.append(view)
            del self._view_history[:-50]

    def _show_view(self, view: tuple[float, float, float, float], remember: bool = True) -> None:
        if remember:
            self._remember_view()
        self._axes.set_xlim(view[0], view[1])
        self._axes.set_ylim(view[2], view[3])
        self.toolbar.push_current()          # so the toolbar's back/forward know it too
        self._canvas.draw_idle()

    def show_full(self) -> None:
        """Show the whole image (button, F / Home key, middle-click, toolbar Home)."""
        self._leave_toolbar_mode()
        full = self.full_view()
        if full is None:
            return
        self._show_view(full)

    def zoom_in(self) -> None:
        self.zoom(1 / ZOOM_STEP)

    def zoom_out(self) -> None:
        self.zoom(ZOOM_STEP)

    def zoom(self, factor: float, centre: tuple[float, float] | None = None) -> None:
        """Zoom by ``factor`` (< 1 in) about ``centre`` (default: the middle of
        the view); zooming out stops at the full image."""
        self._leave_toolbar_mode()
        if self._raw is None:
            return
        self._show_view(zoom_view(self.view, factor, centre, self.full_view()))

    def pan(self, dx: float, dy: float) -> None:
        """Move the view by fractions of its width / height (arrow keys)."""
        if self._raw is None:
            return
        self._show_view(pan_view(self.view, dx, dy))

    def back_view(self) -> None:
        """Return to the view before the last zoom / pan / full image."""
        self._leave_toolbar_mode()
        while self._view_history:
            view = self._view_history.pop()
            if view != self.view:
                self._show_view(view, remember=False)
                return

    def _on_key(self, event) -> None:
        key = (event.key or "").lower()
        if key == "escape":
            self._leave_toolbar_mode()
        elif key in ("+", "="):
            self.zoom_in()
        elif key in ("-", "_"):
            self.zoom_out()
        elif key in ("f", "home", "0"):
            self.show_full()
        elif key == "backspace":
            self.back_view()
        elif key in ("left", "right", "up", "down"):
            dx = {"left": -PAN_STEP, "right": PAN_STEP}.get(key, 0.0)
            dy = {"down": -PAN_STEP, "up": PAN_STEP}.get(key, 0.0)
            self.pan(dx, dy)

    # -- public API --------------------------------------------------------

    def set_image(
        self,
        image: np.ndarray | None,
        *,
        keep_view: bool = False,
        keep_limits: bool | None = None,
    ) -> None:
        """Show ``image``.

        ``keep_view`` preserves the current zoom, which is what you want when
        stepping through frames of a stack but not when opening a new file.
        ``keep_limits`` defaults to ``keep_view``: a genuinely new image gets
        fresh colour limits, because carrying the previous image's limits over
        is the classic "why is my image black?".
        """
        if keep_limits is None:
            keep_limits = keep_view

        self._raw = image
        if image is None:
            self._clear_overlays()
            self._axes.clear()
            self._connect_view_callbacks()
            self._apply_title()
            self._image_artist = None
            self._canvas.draw_idle()
            return

        xlim = self._axes.get_xlim() if keep_view and self._image_artist else None
        ylim = self._axes.get_ylim() if keep_view and self._image_artist else None

        if self._limits is None or not keep_limits:
            self._limits = auto_limits(image, self._scaling)

        display = apply_scaling(image, self._scaling)

        if self._image_artist is None or self._image_artist.get_array().shape != image.shape:
            self._clear_overlays()
            self._axes.clear()
            self._connect_view_callbacks()
            self._image_artist = self._axes.imshow(
                display,
                origin="lower",
                cmap=self._colormap,
                vmin=self._limits[0],
                vmax=self._limits[1],
                interpolation="nearest",
                aspect="equal",
            )
            self._axes.set_xlabel("x (pixels)")
            self._axes.set_ylabel("y (pixels)")
            # clear() above dropped any q axes (they are child axes).
            self._secondary_axes = []
            self._apply_q_axes()
            self._apply_title()
            self._attach_colorbar()
        else:
            self._image_artist.set_data(display)
            self._image_artist.set_clim(*self._limits)

        if xlim is not None:
            self._axes.set_xlim(xlim)
            self._axes.set_ylim(ylim)
        else:
            self._view_history.clear()     # a new image: earlier views do not apply

        self._canvas.draw_idle()

    def set_scaling(self, scaling: str, *, rescale: bool = True) -> None:
        self._scaling = scaling
        if rescale and self._raw is not None:
            self._limits = auto_limits(self._raw, scaling)
        self.refresh()

    def set_colormap(self, colormap: str) -> None:
        self._colormap = colormap
        if self._image_artist is not None:
            self._image_artist.set_cmap(colormap)
            self._canvas.draw_idle()

    def set_limits(self, low: float, high: float) -> None:
        if high <= low:
            high = low + 1e-9
        self._limits = (low, high)
        if self._image_artist is not None:
            self._image_artist.set_clim(low, high)
            self._canvas.draw_idle()

    def autoscale(self) -> tuple[float, float]:
        """Recompute colour limits from the current image and apply them."""
        if self._raw is None:
            return (0.0, 1.0)
        self._limits = auto_limits(self._raw, self._scaling)
        self.set_limits(*self._limits)
        return self._limits

    @property
    def limits(self) -> tuple[float, float]:
        return self._limits or (0.0, 1.0)

    @property
    def scaling(self) -> str:
        return self._scaling

    def reset_view(self) -> None:
        """Show the whole detector."""
        self._axes.autoscale(enable=True)
        self._axes.relim()
        if self._raw is not None:
            rows, columns = self._raw.shape
            self._axes.set_xlim(-0.5, columns - 0.5)
            self._axes.set_ylim(-0.5, rows - 0.5)
        self._canvas.draw_idle()

    def set_view(
        self, x_min: float, x_max: float, y_min: float, y_max: float
    ) -> None:
        """Show exactly this region, in 0-based data coordinates.

        Degenerate or inverted ranges are ignored rather than clamped: they
        come from half-typed numbers in the viewer's range fields, and
        applying them would blank the image mid-edit.
        """
        if x_max <= x_min or y_max <= y_min:
            return
        self._axes.set_xlim(x_min, x_max)
        self._axes.set_ylim(y_min, y_max)
        self._canvas.draw_idle()

    @property
    def view(self) -> tuple[float, float, float, float]:
        """Visible region as (x_min, x_max, y_min, y_max)."""
        x_min, x_max = self._axes.get_xlim()
        y_min, y_max = self._axes.get_ylim()
        return (float(x_min), float(x_max), float(y_min), float(y_max))

    def full_view(self) -> tuple[float, float, float, float] | None:
        """The whole-image region, without changing the current view."""
        if self._raw is None:
            return None
        rows, columns = self._raw.shape
        return (-0.5, columns - 0.5, -0.5, rows - 0.5)

    def set_title(self, text: str) -> None:
        """Caption shown above the image -- normally the file name.

        Stored as well as applied, because ``Axes.clear()`` removes the title
        and every differently-shaped image clears the axes.
        """
        self._title = text or ""
        self._apply_title()
        self._canvas.draw_idle()

    def _apply_title(self) -> None:
        # Monospaced so a changing frame number does not shuffle the name
        # sideways while stepping through a stack.
        self._axes.set_title(
            self._title, fontsize=10, fontfamily="monospace", loc="center"
        )

    def mark_beam_centre(self, x: float | None, y: float | None) -> None:
        """Draw a crosshair at the beam centre (0-based array coordinates)."""
        if x is None or y is None:
            self.set_overlay("beam", [])
            return
        self.set_overlay(
            "beam",
            [dict(x=[x], y=[y], marker="+", markersize=18, markeredgewidth=1.5,
                  color="white", linestyle="none")],
        )

    def set_overlay(self, key: str, lines: list[dict]) -> None:
        """Replace overlay layer ``key`` with ``lines``.

        Each entry is ``dict(x=..., y=..., **plot_kwargs)`` in 0-based data
        coordinates.  An empty list just clears the layer.

        Layers do not survive an image of a different shape (the axes are
        cleared then), so callers redraw them after ``set_image``.  Nothing is
        drawn while no image is shown.

        ``scalex``/``scaley`` are off so an overlay never moves the view: a
        beam centre or ring lying off the detector -- normal for a tilted
        WAXS detector -- would otherwise zoom the image out to include it.
        """
        for artist in self._overlays.pop(key, []):
            self._remove_artist(artist)
        if lines and self._image_artist is not None:
            artists = []
            for line in lines:
                style = dict(line)
                xs, ys = style.pop("x"), style.pop("y")
                # Above image overlays (zorder 2), whatever order they were added.
                style.setdefault("zorder", 3)
                artists.extend(self._axes.plot(xs, ys, scalex=False, scaley=False, **style))
            self._overlays[key] = artists
        self._canvas.draw_idle()

    def set_image_overlay(self, key: str, rgba: np.ndarray | None) -> None:
        """Replace layer ``key`` with an RGBA image drawn over the detector.

        ``rgba`` is ``(rows, cols, 4)`` uint8 in the same orientation as the
        image (used to tint masked or selected pixels).  None clears it.
        The view is restored afterwards: ``imshow`` would otherwise reset a
        zoomed-in view to the full image.
        """
        for artist in self._overlays.pop(key, []):
            self._remove_artist(artist)
        if rgba is not None and self._image_artist is not None:
            rows, columns = rgba.shape[:2]
            xlim, ylim = self._axes.get_xlim(), self._axes.get_ylim()
            artist = self._axes.imshow(
                rgba, origin="lower", interpolation="nearest", aspect="equal",
                extent=(-0.5, columns - 0.5, -0.5, rows - 0.5), zorder=2,
            )
            self._axes.set_xlim(xlim)
            self._axes.set_ylim(ylim)
            self._overlays[key] = [artist]
        self._canvas.draw_idle()

    @staticmethod
    def _remove_artist(artist) -> None:
        # remove() raises on an artist whose axes was already cleared; it is
        # going away regardless.
        try:
            artist.remove()
        except (NotImplementedError, ValueError, AttributeError):
            pass

    def refresh(self) -> None:
        self.set_image(self._raw, keep_view=True)

    # -- events ------------------------------------------------------------

    def _connect_view_callbacks(self) -> None:
        """(Re)subscribe to axis-limit changes.

        Must be called after every ``Axes.clear()``: clearing drops the
        xlim/ylim callbacks while keeping the same registry object, so the
        subscription looks intact but silently stops firing.  Verified
        against matplotlib 3.10 -- see ``TestAxesClearDropsLimitCallbacks``.
        """
        self._axes.callbacks.connect("xlim_changed", self._on_axes_view_changed)
        self._axes.callbacks.connect("ylim_changed", self._on_axes_view_changed)

    def _on_axes_view_changed(self, _axes) -> None:
        self.view_changed.emit(*self.view)

    def _attach_colorbar(self) -> None:
        """Create the colourbar once, then re-point it at each new image.

        Creating a fresh colourbar per image is the obvious implementation and
        it is wrong: ``Figure.colorbar(ax=...)`` steals ``fraction`` of the
        *current* axes rectangle every time, so the image shrinks a few
        percent on every load (measured: 0.724 -> 0.449 of the figure width
        over eight loads).  Removing the old one first does not help either,
        because ``Axes.clear()`` has already detached the old mappable and
        ``Colorbar.remove()`` then fails to restore the parent's position.
        """
        if self._colorbar is None:
            self._colorbar = self._figure.colorbar(
                self._image_artist, ax=self._axes, fraction=0.046, pad=0.02
            )
        else:
            self._colorbar.update_normal(self._image_artist)

    def _clear_overlays(self) -> None:
        """Drop every overlay layer.

        ``remove()`` raises ``NotImplementedError`` on an artist whose axes
        has already been cleared, so failures are tolerated: the artist is
        going away regardless.
        """
        for artists in self._overlays.values():
            for artist in artists:
                self._remove_artist(artist)
        self._overlays.clear()
        # The rubber band is an axes child too.  Two of the three callers are
        # about to clear the axes, so letting a stale reference survive would
        # leave a later remove() pointing at a detached artist.
        self._remove_rubber_band()

    def _toolbar_busy(self) -> bool:
        """True while the matplotlib toolbar owns the mouse.

        The toolbar's own zoom and pan modes stay available; when one is
        active the press belongs to it, and running our handling as well
        would pan twice as fast or zoom to the wrong box.
        """
        toolbar = getattr(self._canvas, "toolbar", None)
        return bool(toolbar is not None and getattr(toolbar, "mode", ""))

    def _on_motion(self, event) -> None:
        if self._pan is not None:
            self._drag_pan(event)
            return
        if self._press is not None and event.button == 1:
            self._update_rubber_band(event)

        if event.inaxes is not self._axes or self._raw is None:
            self.cursor_moved.emit("")
            if self.clicks_outside_axes and self._raw is not None:
                self.mouse_moved.emit(*self._data_point(event))
            return
        self.mouse_moved.emit(float(event.xdata), float(event.ydata))
        column, row = int(round(event.xdata)), int(round(event.ydata))
        rows, columns = self._raw.shape
        if not (0 <= row < rows and 0 <= column < columns):
            self.cursor_moved.emit("")
            return
        q = self._q_lookup(column, row) if self._q_lookup is not None else None
        self.cursor_moved.emit(
            format_pixel_readout(column, row, float(self._raw[row, column]), q=q)
        )

    def set_q_axes(self, q_axes) -> None:
        """Show q_y (bottom) and q_z (left) axes, pixels moving to top / right.

        ``q_axes`` is a :class:`~pysaxsproc.viewer.qaxes.QAxes`, or None for
        pixel numbers only (bottom / left, as before).
        """
        if q_axes == self._q_axes:
            return
        self._q_axes = q_axes
        self._apply_q_axes()
        self._canvas.draw_idle()

    @property
    def q_axes_shown(self) -> bool:
        return bool(self._secondary_axes)

    def _apply_q_axes(self) -> None:
        for axis in self._secondary_axes:
            axis.remove()
        self._secondary_axes = []
        axes = self._axes
        q = self._q_axes
        if q is None:
            axes.xaxis.set_ticks_position("bottom")
            axes.xaxis.set_label_position("bottom")
            axes.yaxis.set_ticks_position("left")
            axes.yaxis.set_label_position("left")
            return
        axes.xaxis.set_ticks_position("top")
        axes.xaxis.set_label_position("top")
        axes.yaxis.set_ticks_position("right")
        axes.yaxis.set_label_position("right")
        qy_axis = axes.secondary_xaxis("bottom", functions=(q.qy, q.x_of_qy))
        qy_axis.set_xlabel("q$_y$ (Å$^{-1}$)")
        qz_axis = axes.secondary_yaxis("left", functions=(q.qz, q.y_of_qz))
        qz_axis.set_ylabel("q$_z$ (Å$^{-1}$)")
        self._secondary_axes = [qy_axis, qz_axis]

    def set_q_lookup(self, lookup) -> None:
        """Set ``lookup(column, row) -> q`` (0-based), or None to hide q.

        A callable rather than a q-map array: the pixel under the cursor is
        all that is needed, and recomputing one value is cheaper than keeping
        a detector-sized map in step with every geometry edit.
        """
        self._q_lookup = lookup

    # -- mouse bindings ----------------------------------------------------
    #
    # Modelled on SAXSimageviewer / MATLAB:
    #
    #   right button held   -> pan
    #   left button dragged -> rubber-band zoom to the box
    #   left button clicked -> pick a pixel (beam centre)
    #   scroll wheel        -> zoom in/out about the cursor
    #
    # Zoom and pick share the left button, so the two are told apart on
    # *release* by how far the pointer moved (see interaction.is_drag).
    # Nothing is emitted on press, which is why there is no press handler
    # for picking.

    def _data_point(self, event) -> tuple[float, float]:
        """Event position in data coordinates, valid outside the axes too."""
        if event.inaxes is self._axes and event.xdata is not None:
            return float(event.xdata), float(event.ydata)
        x, y = self._axes.transData.inverted().transform((event.x, event.y))
        return float(x), float(y)

    def _on_press(self, event) -> None:
        if self._toolbar_busy():
            return
        if event.inaxes is self._axes:
            self._canvas.setFocus()          # so + / - / F / arrow keys work
        if event.inaxes is not self._axes:
            # Outside the image: only a left click, and only when asked for.
            if not (self.clicks_outside_axes and event.button == 1 and self._raw is not None):
                return
        if event.button in (2, 3):
            # Right or middle button: pan.  Limits are captured once, at
            # press, and every motion event is applied to *those* --
            # accumulating per-event deltas instead drifts, because each one
            # is measured against limits the previous one already moved.
            self._remember_view()
            self._pan_button = event.button
            self._pan_moved = False
            self._pan = (
                event.x,
                event.y,
                self._axes.get_xlim(),
                self._axes.get_ylim(),
            )
        elif event.button == 1:
            if getattr(event, "dblclick", False):
                self._press = None
                self.pixel_double_clicked.emit(*self._data_point(event))
                return
            self._press = (event.x, event.y)

    def _drag_pan(self, event) -> None:
        start_x, start_y, xlim, ylim = self._pan
        if is_drag(start_x, start_y, event.x, event.y):
            self._pan_moved = True
        inverse = self._axes.transData.inverted()
        x0, y0 = inverse.transform((start_x, start_y))
        x1, y1 = inverse.transform((event.x, event.y))
        # Panning does not change the scale, so a delta measured through the
        # current transform is still correct against the captured limits.
        self._axes.set_xlim(*shift_limits(xlim, x0 - x1))
        self._axes.set_ylim(*shift_limits(ylim, y0 - y1))
        self._canvas.draw_idle()

    def _update_rubber_band(self, event) -> None:
        start_x, start_y = self._press
        if not is_drag(start_x, start_y, event.x, event.y):
            return
        inverse = self._axes.transData.inverted()
        x0, y0 = inverse.transform((start_x, start_y))
        x1, y1 = inverse.transform((event.x, event.y))
        x_low, x_high = ordered_span(x0, x1)
        y_low, y_high = ordered_span(y0, y1)

        if self._rubber_band is None:
            self._rubber_band = Rectangle(
                (x_low, y_low),
                x_high - x_low,
                y_high - y_low,
                fill=False,
                edgecolor="white",
                linestyle="--",
                linewidth=1.0,
            )
            self._axes.add_patch(self._rubber_band)
        else:
            self._rubber_band.set_bounds(x_low, y_low, x_high - x_low, y_high - y_low)
        self._canvas.draw_idle()

    def _on_release(self, event) -> None:
        if event.button in (2, 3) and self._pan is not None:
            moved = self._pan_moved or is_drag(self._pan[0], self._pan[1], event.x, event.y)
            self._pan = None
            if moved:
                self.toolbar.push_current()
            elif event.button == 2:
                self.show_full()             # middle-click: the whole image
            return
        if event.button != 1 or self._press is None:
            return

        start_x, start_y = self._press
        self._press = None
        dragged = is_drag(start_x, start_y, event.x, event.y)
        self._remove_rubber_band()

        if not dragged:
            # A click, not a zoom.  Released outside the axes normally means
            # the user slipped off the edge, so there is no pixel to pick --
            # unless outside clicks were asked for (see clicks_outside_axes).
            if event.inaxes is self._axes and event.xdata is not None:
                self.pixel_clicked.emit(float(event.xdata), float(event.ydata))
            elif self.clicks_outside_axes and self._raw is not None:
                self.pixel_clicked.emit(*self._data_point(event))
            return

        # Release may be outside the axes -- event.xdata is None there, so
        # the box is built from screen coordinates, which are always valid.
        inverse = self._axes.transData.inverted()
        x0, y0 = inverse.transform((start_x, start_y))
        x1, y1 = inverse.transform((event.x, event.y))
        # Each axis is checked separately: a deliberately thin box (zoom in
        # x only, across a whole detector row) would otherwise be rejected
        # wholesale as degenerate and do nothing at all.
        x_range = (
            ordered_span(x0, x1)
            if is_drag(start_x, 0, event.x, 0)
            else self._axes.get_xlim()
        )
        y_range = (
            ordered_span(y0, y1)
            if is_drag(0, start_y, 0, event.y)
            else self._axes.get_ylim()
        )
        self._remember_view()
        self.set_view(*x_range, *y_range)
        self.toolbar.push_current()

    def _remove_rubber_band(self) -> None:
        if self._rubber_band is None:
            return
        try:
            self._rubber_band.remove()
        except (NotImplementedError, ValueError, AttributeError):
            pass
        self._rubber_band = None
        self._canvas.draw_idle()

    def _on_scroll(self, event) -> None:
        """Zoom about the cursor, keeping the pointed-at pixel fixed."""
        if event.inaxes is not self._axes or self._toolbar_busy():
            return
        factor = 0.8 if event.button == "up" else 1.25
        # Zooming out stops at the full image (see interaction.zoom_view).
        view = zoom_view(self.view, factor, (event.xdata, event.ydata), self.full_view())
        if not self._view_history or factor < 1:
            self._remember_view()
        self._axes.set_xlim(view[0], view[1])
        self._axes.set_ylim(view[2], view[3])
        self._canvas.draw_idle()
