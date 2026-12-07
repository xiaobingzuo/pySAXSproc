"""The "Show maps" window of the 2D → 1D tab.

Draws :mod:`pysaxsproc.conversion.maps_view` panels in one figure.  All
panels share their axes, so zooming into a module gap on one zooms every
map to the same pixels -- which is how a mask that is off by a few pixels,
or a q-index map that does not match the q map, gets noticed.
"""

from __future__ import annotations

import numpy as np

from ..viewer.qtcompat import Figure, FigureCanvasQTAgg, NavigationToolbar2QT, QtCore, QtWidgets
from .maps_view import MapPanel


class MapsWindow(QtWidgets.QWidget):
    """A separate top-level window; refresh or open a setup file from it."""

    def __init__(self, on_refresh, on_open_file, parent=None) -> None:
        super().__init__(parent, QtCore.Qt.WindowType.Window)
        self.setWindowTitle("pySAXSproc — maps")
        self.resize(1300, 820)
        self._figure = Figure(figsize=(12, 7), layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._source = QtWidgets.QLabel()
        self._source.setWordWrap(True)
        self._source.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)

        refresh = QtWidgets.QPushButton("Current maps")
        refresh.setToolTip("The maps in use now — exactly what Save setup would write")
        refresh.clicked.connect(on_refresh)
        open_file = QtWidgets.QPushButton("Maps stored in a setup file…")
        open_file.setToolTip("Show the qMap / qCMap / qRMap / mask saved in a .mat, "
                             "as MATLAB or pySAXSproc wrote them")
        open_file.clicked.connect(on_open_file)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(refresh)
        buttons.addWidget(open_file)
        buttons.addStretch(1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self._source)
        layout.addWidget(NavigationToolbar2QT(self._canvas, self))
        layout.addWidget(self._canvas, 1)
        self.panel_titles: list[str] = []
        self.panel_stats: list[str] = []

    def show_panels(self, panels: list[MapPanel], source: str) -> None:
        self._figure.clear()
        self.panel_titles = [panel.title for panel in panels]
        self.panel_stats = [panel.stats for panel in panels]
        self._source.setText(source)
        if not panels:
            self._figure.text(0.5, 0.5, "No maps to show", ha="center", va="center")
            self._canvas.draw_idle()
            return
        columns = 3 if len(panels) > 4 else 2
        rows = int(np.ceil(len(panels) / columns))
        first = None
        for index, panel in enumerate(panels):
            same_shape = first is not None and panel.data.shape[:2] == first.images[0].get_array().shape[:2]
            axes = self._figure.add_subplot(
                rows, columns, index + 1,
                sharex=first if same_shape else None, sharey=first if same_shape else None)
            if panel.data.ndim == 3:
                axes.imshow(panel.data, origin="lower", interpolation="nearest")
            else:
                kwargs = dict(vmin=0, vmax=1) if panel.discrete else {}
                artist = axes.imshow(panel.data, origin="lower", interpolation="nearest",
                                     cmap=panel.cmap, **kwargs)
                self._figure.colorbar(artist, ax=axes, fraction=0.046, pad=0.02)
            axes.set_title(f"{panel.title}\n{panel.stats}", fontsize=9)
            axes.tick_params(labelsize=7)
            if first is None:
                first = axes
        self._canvas.draw_idle()
