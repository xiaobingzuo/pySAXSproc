"""Drive the real GUI offscreen: Viewer -> Calibration -> shared session.

Skipped when PyQt6 is not installed (the original development sandbox had
none, which is why the Phase 1 widgets were only syntax-checked).  Where it
can run, it exercises the actual widgets and signal wiring rather than the
Qt-free maths, which ``test_calibration.py`` already covers.
"""

import os
import sys
import tempfile
import unittest

import numpy as np

# Must be set before the first QApplication exists.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Never read or overwrite the user's real settings (home folder etc.).
_SETTINGS_DIR = tempfile.mkdtemp()
os.environ["PYSAXSPROC_SETTINGS"] = os.path.join(_SETTINGS_DIR, "test_settings.ini")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

try:
    from PyQt6 import QtWidgets  # noqa: F401
    import tifffile  # noqa: F401

    HAVE_GUI = True
except ImportError:  # pragma: no cover - depends on the environment
    HAVE_GUI = False

from pysaxsproc.calibration import TiltGeometry, q_at  # noqa: E402
from pysaxsproc.model import CALIBRANT_STANDARDS  # noqa: E402

#: The geometry of the real MATLAB example: Pilatus300K, beam off-detector.
TRUTH = TiltGeometry.from_values(242.9, 927.8, 420.5, 15.0, 13.3, 0.172)


def write_calibrant_tiff(path, seed=0):
    """A tilted Agbeh WAXS pattern, saved the way a detector file would be.

    The loader flips files up-down (MATLAB's ``flipud``), so the pattern is
    generated in display coordinates and flipped back before writing.
    """
    import tifffile

    rows, columns = np.mgrid[1:620, 1:488]
    q = q_at(columns, rows, TRUTH)
    rings = CALIBRANT_STANDARDS["Agbeh_WAXS"].active_q()
    expected = 50.0 + sum(1e3 * np.exp(-((q - r) ** 2) / (2 * 0.005**2)) for r in rings)
    display = np.random.default_rng(seed).poisson(expected).astype(np.int32)
    tifffile.imwrite(path, np.flipud(display))


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestCalibrationWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])
        cls.folder = tempfile.TemporaryDirectory()
        cls.first = os.path.join(cls.folder.name, "agbh_001.tif")
        cls.second = os.path.join(cls.folder.name, "agbh_002.tif")
        write_calibrant_tiff(cls.first, seed=0)
        write_calibrant_tiff(cls.second, seed=1)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        from pysaxsproc.app import MainWindow

        self.window = MainWindow()
        self.window.show()
        self.panel = self.window.calibration
        self.session = self.window.session
        self.window.viewer.open_path(self.first)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _set_start(self, dx, dy, sdd_factor, dyaw):
        """Type a starting geometry into the panel, as a user would."""
        self.panel._beam_x_spin.setValue(TRUTH.beam_x + dx)
        self.panel._beam_y_spin.setValue(TRUTH.beam_y + dy)
        self.panel._sdd_spin.setValue(TRUTH.sdd_px * 0.172 * sdd_factor)
        self.panel._yaw_spin.setValue(TRUTH.yaw_deg + dyaw)
        self.panel._energy_spin.setValue(13.3)

    def test_image_load_configures_the_panel_for_the_detector(self):
        self.assertEqual(self.session.geometry.detector, "Pilatus300K")
        self.assertEqual(self.panel._detector_box.currentText(), "Pilatus300K")
        self.assertEqual(self.panel._standard_box.currentText(), "Agbeh_WAXS")
        self.assertEqual(self.panel._band_spin.value(), 20)
        self.assertEqual(self.panel._beam_x_spin.value(), 236.0)
        self.assertIn("487 × 619", self.panel._size_label.text())

    def test_refine_recovers_the_geometry_and_updates_the_session(self):
        self.window.tabs.setCurrentWidget(self.panel)
        self.app.processEvents()
        self._set_start(dx=2.0, dy=-2.0, sdd_factor=1.003, dyaw=0.1)
        self.panel.refine()
        self.panel.refine()

        geometry = self.session.geometry
        self.assertAlmostEqual(geometry.beam_x, TRUTH.beam_x, delta=0.3)
        self.assertAlmostEqual(geometry.beam_y, TRUTH.beam_y, delta=0.3)
        self.assertAlmostEqual(geometry.sdd_mm, 420.5, delta=0.3)
        self.assertAlmostEqual(geometry.yaw_deg, 15.0, delta=0.05)
        self.assertEqual(geometry.calibrant_name, "Agbeh_WAXS")
        self.assertEqual(geometry.calibrant_image_file, "agbh_001.tif")

        # Overlays drawn on the calibration canvas.
        self.assertTrue(self.panel.canvas._overlays.get("rings"))
        self.assertTrue(self.panel.canvas._overlays.get("peaks"))
        self.assertIn("peaks on", self.panel._result_label.text())

        # The viewer sees the same geometry: q readout and the Image panel,
        # but no beam-centre cross (removed at the user's request).
        viewer_canvas = self.window.viewer.canvas
        self.assertFalse(viewer_canvas._overlays.get("beam"))
        q = viewer_canvas._q_lookup(100, 300)
        self.assertAlmostEqual(q, float(q_at(101, 301, TRUTH)), places=3)
        info = self.window.viewer._info_label.text()
        self.assertIn(f"({geometry.beam_x:.2f}, {geometry.beam_y:.2f}) calibration", info)
        self.assertIn(f"{geometry.sdd_mm:.2f} mm calibration", info)

    def test_overlays_do_not_move_the_view(self):
        # The beam centre (y = 928) is off this 619-row detector; drawing
        # its marker must not zoom the image out to include it.
        self.window.tabs.setCurrentWidget(self.panel)
        self.app.processEvents()
        _, _, y_min, y_max = self.panel.canvas.view
        self.assertLess(y_max, 620)
        _, _, y_min, y_max = self.window.viewer.canvas.view
        self.assertLess(y_max, 620)

    def test_pick_beam_centre_converts_to_one_based(self):
        self.panel._pick_button.setChecked(True)
        self.panel.canvas.pixel_clicked.emit(99.0, 199.0)
        self.assertEqual(self.session.geometry.beam_x, 100.0)
        self.assertEqual(self.session.geometry.beam_y, 200.0)
        self.assertFalse(self.panel._pick_button.isChecked())
        # A second click without re-arming does nothing.
        self.panel.canvas.pixel_clicked.emit(10.0, 10.0)
        self.assertEqual(self.session.geometry.beam_x, 100.0)

    def test_load_matlab_setup_file(self):
        from scipy.io import savemat

        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        path = os.path.join(self.folder.name, "setup.mat")
        savemat(path, {"waxs": {
            "BeamXY": np.array([240.5, 925.25]), "SDD": 421.0, "yaw": 15.2,
            "eng": 13.1, "isPilatus2m": 0, "calibrantName": "Agbeh_WAXS",
            "calibrantQValues": np.array([0.96867, 1.0763, 1.18393]),
        }})
        original = W.QFileDialog.getOpenFileName
        W.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (path, ""))
        try:
            self.panel._on_load_setup()
        finally:
            W.QFileDialog.getOpenFileName = original

        self.assertEqual(self.panel._beam_x_spin.value(), 240.5)
        self.assertEqual(self.panel._beam_y_spin.value(), 925.25)
        self.assertAlmostEqual(self.session.geometry.sdd_mm, 421.0)
        self.assertAlmostEqual(self.panel._energy_spin.value(), 13.1)
        self.assertEqual(self.panel._active_q(), [0.96867, 1.0763, 1.18393])

    def test_stepping_to_the_next_file_keeps_the_calibration(self):
        self._set_start(dx=0.0, dy=0.0, sdd_factor=1.0, dyaw=0.0)
        self.window.viewer.open_path(self.second)
        self.app.processEvents()
        self.assertEqual(self.session.image.name, "agbh_002.tif")
        self.assertAlmostEqual(self.session.geometry.beam_x, TRUTH.beam_x)
        self.assertAlmostEqual(self.panel._beam_y_spin.value(), TRUTH.beam_y)

    def test_energy_defaults_to_13_3_kev(self):
        from pysaxsproc.app import MainWindow

        fresh = MainWindow()
        try:
            self.assertEqual(fresh.calibration._energy_spin.value(), 13.3)
        finally:
            fresh.close()
            fresh.deleteLater()

    def test_refine_mask_is_loaded_shown_and_used(self):
        from pysaxsproc.conversion.masks import write_mask

        self.window.tabs.setCurrentWidget(self.panel)
        self.app.processEvents()
        self.assertIn("Mask: none", self.panel._mask_label.text())
        mask = np.ones((619, 487))
        mask[:, :244] = 0                      # left half bad
        path = os.path.join(self.folder.name, "half.bmp")
        write_mask(path, mask)
        self.assertTrue(self.panel.load_refine_mask(path))
        self.assertIn("half.bmp", self.panel._mask_label.text())
        self.assertTrue(self.panel.canvas._overlays.get("mask"))
        self.assertIsNone(self.session.mask)   # refine-only, not the session mask

        self._set_start(dx=1.0, dy=-1.0, sdd_factor=1.002, dyaw=0.05)
        self.panel.refine()
        points = np.vstack([ring.points for ring in self.panel._peaks])
        self.assertTrue(np.all(points[:, 0] > 244))   # no peaks in the masked half

        self.panel._on_clear_refine_mask()
        self.assertIn("Mask: none", self.panel._mask_label.text())
        self.assertFalse(self.panel.canvas._overlays.get("mask"))

    def test_refine_mask_of_wrong_size_is_refused(self):
        from pysaxsproc.conversion.masks import write_mask
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        path = os.path.join(self.folder.name, "small.bmp")
        write_mask(path, np.ones((10, 10)))
        original = W.QMessageBox.warning
        W.QMessageBox.warning = staticmethod(lambda *a, **k: None)
        try:
            self.assertFalse(self.panel.load_refine_mask(path))
        finally:
            W.QMessageBox.warning = original

    def _display_fields(self, tab):
        if tab is self.window.conversion:
            return tab._display_low_spin, tab._display_high_spin
        return tab._low_spin, tab._high_spin

    def test_display_opens_on_log_0_to_5_and_keeps_manual_limits(self):
        for tab in (self.panel, self.window.mask, self.window.conversion):
            with self.subTest(tab=type(tab).__name__):
                self.window.tabs.setCurrentWidget(tab)
                self.app.processEvents()
                low, high = self._display_fields(tab)
                self.assertEqual(tab.canvas.scaling, "log")
                self.assertEqual(tab.canvas.limits, (0.0, 5.0))
                self.assertEqual((low.value(), high.value()), (0.0, 5.0))

                low.setValue(1.9)
                high.setValue(2.6)
                self.assertEqual(tab.canvas.limits, (1.9, 2.6))
                # The next image keeps them (only Auto scale changes them).
                self.window.viewer.open_path(self.second)
                self.app.processEvents()
                self.assertEqual(tab.canvas.limits, (1.9, 2.6))
                self.assertEqual((low.value(), high.value()), (1.9, 2.6))
                tab._on_autoscale()
                self.assertNotEqual(tab.canvas.limits, (1.9, 2.6))
                self.assertAlmostEqual(high.value(), tab.canvas.limits[1], places=3)
                self.window.viewer.open_path(self.first)
                self.app.processEvents()

    def test_value_columns_are_wide_enough(self):
        p = self.panel
        for spin, sample in ((p._beam_x_spin, "-99999.999"), (p._sdd_spin, "-99999.999"),
                             (p._ring_spins[0], "99.99999")):
            self.assertGreaterEqual(spin.width(), spin.fontMetrics().horizontalAdvance(sample))
        self.assertLess(p._d_beam_x_spin.width(), p._beam_x_spin.width())

    def test_ring_values_change_only_by_typing(self):
        from PyQt6.QtTest import QTest

        from pysaxsproc.viewer.qtcompat import QtCore as C
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        self.window.tabs.setCurrentWidget(self.panel)
        self.app.processEvents()
        for spin in self.panel._ring_spins:
            self.assertEqual(spin.buttonSymbols(), W.QAbstractSpinBox.ButtonSymbols.NoButtons)
        ring = self.panel._ring_spins[0]
        before = ring.value()
        ring.setFocus()
        QTest.keyClick(ring, C.Qt.Key.Key_Up)
        self.assertEqual(ring.value(), before)
        ring.selectAll()
        QTest.keyClicks(ring, "0.86200")
        QTest.keyClick(ring, C.Qt.Key.Key_Return)
        self.assertEqual(ring.value(), 0.862)
        self.assertIn(0.862, self.panel._active_q())

    def test_geometry_columns_have_the_requested_widths(self):
        from pysaxsproc.calibration.panel import RANGE_COLUMN_DIGITS, VALUE_COLUMN_DIGITS

        self.window.tabs.setCurrentWidget(self.panel)
        self.app.processEvents()
        p = self.panel
        digit = p._beam_x_spin.fontMetrics().horizontalAdvance("0")
        for spin in (p._beam_x_spin, p._beam_y_spin, p._sdd_spin, p._yaw_spin, p._energy_spin):
            self.assertEqual(spin.width(), round(VALUE_COLUMN_DIGITS * digit))
        for spin in (p._d_beam_x_spin, p._d_beam_y_spin, p._d_sdd_spin, p._d_yaw_spin):
            self.assertEqual(spin.width(), round(RANGE_COLUMN_DIGITS * digit))
        # Value column 25 % narrower than the old 172 px, range wider by the same.
        self.assertAlmostEqual(VALUE_COLUMN_DIGITS / (VALUE_COLUMN_DIGITS + RANGE_COLUMN_DIGITS),
                               129 / 243, places=3)

    def test_detector_choice_loads_its_preset(self):
        index = self.panel._detector_box.findText("Pilatus2M")
        self.panel._detector_box.setCurrentIndex(index)
        self.panel._detector_box.activated.emit(index)
        self.assertEqual(self.session.geometry.detector, "Pilatus2M")
        self.assertEqual(self.panel._sdd_spin.value(), 7500.0)
        self.assertEqual(self.panel._standard_box.currentText(), "Agbeh_SAXS")
        # The real image size still wins over the preset's.
        self.assertEqual(self.session.geometry.rows, 619)


#: An untilted SAXS-like detector that matches no preset ("Other").
SAXS_TRUTH = TiltGeometry.from_values(100.5, 110.5, 1500.0, 0.0, 12.0, 0.172)
SAXS_SHAPE = (200, 220)


def write_saxs_tiff(path, scale=1.0):
    """Power-law scattering plus a few flagged (-1) pixels; display = flipud(file)."""
    import tifffile

    rows, columns = np.mgrid[1 : SAXS_SHAPE[0] + 1, 1 : SAXS_SHAPE[1] + 1]
    q = q_at(columns, rows, SAXS_TRUTH)
    display = scale * 1e4 * (q + 0.005) ** -1.5 / 1e3
    display[50, 60:70] = -1          # dead pixels, as detectors flag them
    tifffile.imwrite(path, np.flipud(display).astype(np.float32))


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestMaskAndConversionWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from pysaxsproc.app import MainWindow

        self.folder = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.folder.name, "SAXS"))
        self.first = os.path.join(self.folder.name, "SAXS", "S00001.tif")
        self.second = os.path.join(self.folder.name, "SAXS", "S00002.tif")
        write_saxs_tiff(self.first)
        write_saxs_tiff(self.second, scale=2.0)

        self.window = MainWindow()
        self.window.show()
        self.session = self.window.session
        self.window.viewer.open_path(self.first)
        # Stand-in for a calibration: the Calibration tab would put this here.
        g = self.session.geometry
        g.beam_x, g.beam_y, g.sdd_mm, g.energy_kev, g.pixel_size_mm = 100.5, 110.5, 1500.0, 12.0, 0.172
        from pysaxsproc.model import EVENT_GEOMETRY_CHANGED

        self.session.notify(EVENT_GEOMETRY_CHANGED)
        self.mask_tab = self.window.mask
        self.conv = self.window.conversion
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    # -- Mask tab ----------------------------------------------------------

    def test_polygon_mask_and_undo(self):
        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        self.mask_tab.set_tool("polygon")
        for x, y in ((9.5, 9.5), (29.5, 9.5), (29.5, 19.5), (9.5, 19.5)):
            self.mask_tab.canvas.pixel_clicked.emit(x, y)
        self.mask_tab.canvas.pixel_double_clicked.emit(9.5, 19.5)
        self.mask_tab.apply_selection(masked=True)

        mask = self.session.mask
        self.assertEqual(mask.shape, SAXS_SHAPE)
        self.assertEqual(int((mask == 0).sum()), 20 * 10)
        self.assertEqual(mask[15, 20], 0)
        # The Viewer shows masked pixels as zero.
        self.assertEqual(self.session.current_frame()[15, 20], 0)
        self.assertIn("200 masked pixels", self.mask_tab._summary_label.text())

        self.mask_tab.undo()
        self.assertIsNone(self.session.mask)

    def test_no_tool_selected_at_start_and_tools_toggle(self):
        tab = self.mask_tab
        self.assertEqual(tab._tool, "none")
        self.assertFalse(any(b.isChecked() for b in tab._tool_buttons.values()))
        self.assertIn(":checked", tab._tool_buttons["polygon"].styleSheet())
        tab._tool_buttons["polygon"].click()
        self.assertEqual(tab._tool, "polygon")
        self.assertTrue(tab.canvas.clicks_outside_axes)
        tab._tool_buttons["circle"].click()                      # exclusive
        self.assertEqual(tab._tool, "circle")
        self.assertFalse(tab._tool_buttons["polygon"].isChecked())
        self.assertFalse(tab.canvas.clicks_outside_axes)          # circles don't snap
        tab._tool_buttons["circle"].click()                      # again: back to pan/zoom
        self.assertEqual(tab._tool, "none")
        self.assertFalse(any(b.isChecked() for b in tab._tool_buttons.values()))

    def test_polygon_corners_outside_the_image_snap_to_the_edge(self):
        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        tab = self.mask_tab
        tab.set_tool("polygon")
        # A triangle with two corners far outside the bottom-left of the image.
        for x, y in ((-50.0, -40.0), (40.0, -30.0), (-20.0, 30.0)):
            tab.canvas.pixel_clicked.emit(x, y)
        np.testing.assert_allclose(tab._points, [(-0.5, -0.5), (40.0, -0.5), (-0.5, 30.0)])
        tab.close_polygon()
        selection = tab._selection
        self.assertTrue(selection[0, 0] and selection[0, 39] and selection[29, 0])
        self.assertFalse(selection[0, 41])
        self.assertIsNone(self.session.mask)        # a selection, not yet applied
        tab.apply_selection(masked=True)
        self.assertEqual(self.session.mask[0, 0], 0)

    def test_canvas_reports_clicks_outside_the_axes_only_when_asked(self):
        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        canvas = self.mask_tab.canvas
        received = []
        canvas.pixel_clicked.connect(lambda x, y: received.append((x, y)))
        # A press/release in the figure margin, left of the axes.
        x0, y0 = canvas._axes.transData.transform((-0.5, 50.0))

        class Event:
            inaxes, button, dblclick, xdata, ydata = None, 1, False, None, None
            x, y = x0 - 30, y0

        canvas._on_press(Event)
        canvas._on_release(Event)
        self.assertEqual(received, [])                         # default: ignored
        canvas.clicks_outside_axes = True
        canvas._on_press(Event)
        canvas._on_release(Event)
        self.assertEqual(len(received), 1)
        self.assertLess(received[0][0], -0.5)                  # left of the image
        self.assertAlmostEqual(received[0][1], 50.0, delta=1.0)

    def test_loaded_mask_is_only_a_selection_until_added(self):
        from pysaxsproc.conversion.masks import write_mask
        from pysaxsproc.io import read_mask

        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        tab = self.mask_tab
        tab.new_mask()
        tab.set_tool("rectangle")
        tab.canvas.pixel_clicked.emit(100.0, 100.0)
        tab.canvas.pixel_clicked.emit(110.0, 110.0)
        tab.apply_selection(masked=True)                      # an existing mask: 121 px
        file_mask = np.ones(SAXS_SHAPE)
        file_mask[:10, :] = 0
        path = os.path.join(self.folder.name, "file.bmp")
        write_mask(path, file_mask)
        tab.load_mask_as_selection(read_mask(path))
        self.assertEqual(int((self.session.mask == 0).sum()), 121)   # unchanged
        self.assertIn("not applied until Add to mask", tab._summary_label.text())
        tab.apply_selection(masked=True)                      # = combine
        self.assertEqual(int((self.session.mask == 0).sum()), 121 + 10 * SAXS_SHAPE[1])

    def test_show_mask_or_image_and_manual_range(self):
        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        tab = self.mask_tab
        tab.select_threshold()
        tab.apply_selection(masked=True)
        self.assertTrue(tab._show_mask_button.isChecked())
        self.assertTrue(tab.canvas._overlays.get("mask"))
        tab._show_image_button.click()
        self.assertFalse(tab._show_mask_button.isChecked())
        self.assertFalse(tab.canvas._overlays.get("mask"))
        self.assertIsNotNone(self.session.mask)                # hidden, not removed
        tab._show_mask_button.click()
        self.assertTrue(tab.canvas._overlays.get("mask"))

        tab._low_spin.setValue(1.0)
        tab._high_spin.setValue(3.0)
        self.assertEqual(tab.canvas.limits, (1.0, 3.0))
        tab._on_autoscale()
        self.assertNotEqual(tab.canvas.limits, (1.0, 3.0))
        self.assertAlmostEqual(tab._low_spin.value(), tab.canvas.limits[0], places=3)

    def test_threshold_circle_and_unmask(self):
        self.window.tabs.setCurrentWidget(self.mask_tab)
        self.app.processEvents()
        self.mask_tab.select_threshold()          # default: counts below 0
        self.mask_tab.apply_selection(masked=True)
        self.assertEqual(int((self.session.mask == 0).sum()), 10)  # the flagged pixels

        self.mask_tab.set_tool("circle")
        self.mask_tab.canvas.pixel_clicked.emit(100.0, 100.0)
        self.mask_tab.canvas.pixel_clicked.emit(105.0, 100.0)
        self.mask_tab.apply_selection(masked=True)
        self.assertEqual(self.session.mask[100, 100], 0)
        self.assertEqual(self.session.mask[100, 106], 1)

        self.mask_tab.set_tool("rectangle")
        self.mask_tab.canvas.pixel_clicked.emit(95.0, 95.0)
        self.mask_tab.canvas.pixel_clicked.emit(105.0, 105.0)
        self.mask_tab.apply_selection(masked=False)
        self.assertEqual(self.session.mask[100, 100], 1)
        self.assertEqual(int((self.session.mask == 0).sum()), 10)

    # -- 2D -> 1D tab -----------------------------------------------------

    def _show_conversion(self):
        self.window.tabs.setCurrentWidget(self.conv)
        self.app.processEvents()

    def test_number_fields_change_only_by_typing(self):
        from PyQt6.QtTest import QTest

        from pysaxsproc.viewer.qtcompat import QtCore as C
        from pysaxsproc.viewer.qtcompat import QtGui as G
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        self._show_conversion()
        spins = self.conv.findChildren(W.QAbstractSpinBox)
        self.assertGreater(len(spins), 15)
        for spin in spins:
            self.assertEqual(spin.buttonSymbols(), W.QAbstractSpinBox.ButtonSymbols.NoButtons,
                             spin.objectName() or type(spin).__name__)

        offset = self.conv._offset_spin
        offset.setFocus()
        QTest.keyClick(offset, C.Qt.Key.Key_Up)
        QTest.keyClick(offset, C.Qt.Key.Key_PageUp)
        wheel = G.QWheelEvent(C.QPointF(5, 5), C.QPointF(5, 5), C.QPoint(0, 0),
                              C.QPoint(0, 120), C.Qt.MouseButton.NoButton,
                              C.Qt.KeyboardModifier.NoModifier,
                              C.Qt.ScrollPhase.NoScrollPhase, False)
        W.QApplication.sendEvent(offset, wheel)
        self.assertEqual(offset.value(), 0.0)
        self.assertEqual(self.session.conversion.offset, 0.0)

        offset.selectAll()
        QTest.keyClicks(offset, "12.5")
        QTest.keyClick(offset, C.Qt.Key.Key_Return)
        self.assertEqual(offset.value(), 12.5)
        self.assertEqual(self.session.conversion.offset, 12.5)

    def test_error_model_choice(self):
        self._show_conversion()
        box = self.conv._error_box
        self.assertEqual([box.itemText(i) for i in range(box.count())],
                         ["SEM", "Poisson", "Poisson + gain"])
        self.assertEqual(box.currentText(), "SEM")
        self.assertFalse(self.conv._gain_spin.isEnabled())
        self.assertFalse(self.conv._read_noise_spin.isEnabled())
        sem = self.conv.convert_current()[0].scaled.std_error
        box.setCurrentText("Poisson")
        self.assertEqual(self.session.conversion.error_model, "Poisson")
        poisson = self.conv.convert_current()[0].scaled.std_error
        self.assertFalse(np.allclose(sem, poisson))
        self.conv._write_current_check.setChecked(True)
        path = self.conv.convert_current()[0].output_path
        with open(path) as handle:
            self.assertIn("# I(q) error model: Poisson", handle.read())

        box.setCurrentText("Poisson + gain")
        self.assertTrue(self.conv._gain_spin.isEnabled())
        self.conv._gain_spin.setValue(8.0)
        self.conv._read_noise_spin.setValue(12.0)
        self.assertEqual((self.session.conversion.detector_gain,
                          self.session.conversion.read_noise), (8.0, 12.0))
        path = self.conv.convert_current()[0].output_path
        with open(path) as handle:
            text = handle.read()
        self.assertIn("# I(q) error model: Poisson + gain", text)
        self.assertIn("# Detector gain (ADU/photon): 8; read noise (ADU rms): 12", text)

    def test_current_image_defaults_plot_but_do_not_write(self):
        self._show_conversion()
        self.assertTrue(self.conv._plot_current_check.isChecked())
        self.assertFalse(self.conv._write_current_check.isChecked())
        self.assertFalse(self.conv._plot_batch_check.isChecked())
        results = self.conv.convert_current()
        self.assertEqual(results[0].output_path, "")
        self.assertFalse(os.path.exists(os.path.join(self.folder.name, "SAXS", "Averaged")))
        self.assertEqual(self.conv.plot.line_count, 1)
        self.conv._plot_current_check.setChecked(False)
        self.conv.convert_current()
        self.assertEqual(self.conv.plot.line_count, 1)

    def test_batch_sorts_by_time_reports_progress_and_plots_on_request(self):
        self._show_conversion()
        third = os.path.join(self.folder.name, "SAXS", "A_late_name_first.tif")
        write_saxs_tiff(third, scale=3.0)
        # File times: second oldest, then third, then first -- not name order.
        for path, stamp in ((self.second, 1_000_000), (third, 2_000_000), (self.first, 3_000_000)):
            os.utime(path, (stamp, stamp))
        results = self.conv.convert_paths([self.first, third, self.second])
        self.assertEqual([os.path.basename(r.source_path) for r in results],
                         ["S00002.tif", "A_late_name_first.tif", "S00001.tif"])
        self.assertEqual(self.conv.plot.line_count, 0)        # plotting off by default

        log = self.conv._progress_log.toPlainText()
        self.assertIn("#1/3  S00002.tif", log)
        self.assertIn("#3/3  S00001.tif", log)
        self.assertIn("It: not found", log)
        self.assertIn("Finished: 3 profile(s) from 3 file(s), 0 failed", log)
        self.assertEqual(self.conv._progress_bar.value(), 3)
        self.assertIn("#3 / 3", self.conv._progress_label.text())
        self.assertIn("remaining", self.conv._progress_label.text())
        self.assertFalse(self.conv.batch_running)
        self.assertTrue(self.conv._files_button.isEnabled())

        self.conv._plot_batch_check.setChecked(True)
        self.conv.convert_paths([self.first, self.second])
        self.assertEqual(self.conv.plot.line_count, 2)

    def _many_files(self, count):
        paths = []
        for i in range(count):
            path = os.path.join(self.folder.name, "SAXS", f"P{i:05d}.tif")
            write_saxs_tiff(path, scale=1.0 + i)
            stamp = 1_000_000 + 1000 * (count - i)     # newest name = oldest file
            os.utime(path, (stamp, stamp))
            paths.append(path)
        return paths

    def test_parallel_batch_matches_sequential_and_keeps_time_order(self):
        self._show_conversion()
        paths = self._many_files(6)
        sequential = self.conv.convert_paths(paths)
        self.conv._parallel_check.setChecked(True)
        self.conv._workers_spin.setValue(2)
        parallel = self.conv.convert_paths(paths)
        self.assertEqual([r.source_path for r in parallel], [r.source_path for r in sequential])
        self.assertEqual(os.path.basename(parallel[0].source_path), "P00005.tif")  # oldest
        for a, b in zip(parallel, sequential):
            np.testing.assert_array_equal(a.scaled.intensity, b.scaled.intensity)
        log = self.conv._progress_log.toPlainText()
        self.assertIn("Running in parallel with 2 worker processes", log)
        self.assertIn("with 2 workers.", log)
        self.assertEqual(self.conv._progress_bar.value(), 6)
        self.assertTrue(self.conv._files_button.isEnabled())

    def test_small_batch_runs_one_at_a_time_even_if_parallel_is_on(self):
        self._show_conversion()
        self.conv._parallel_check.setChecked(True)
        self.conv._workers_spin.setValue(4)
        results = self.conv.convert_paths([self.first, self.second])
        self.assertEqual(len(results), 2)
        log = self.conv._progress_log.toPlainText()
        self.assertIn("converting one at a time", log)
        self.assertNotIn("worker processes", log)

    def test_parallel_batch_can_be_stopped(self):
        self._show_conversion()
        paths = self._many_files(8)
        self.conv._parallel_check.setChecked(True)
        self.conv._workers_spin.setValue(2)
        original = self.conv._file_done

        def done_then_stop(*args, **kwargs):
            original(*args, **kwargs)
            self.conv._request_stop()

        self.conv._file_done = done_then_stop
        try:
            results = self.conv.convert_paths(paths)
        finally:
            self.conv._file_done = original
        self.assertLess(len(results), 8)
        self.assertIn("Stop requested", self.conv._progress_log.toPlainText())

    def test_batch_can_be_stopped(self):
        import pysaxsproc.conversion.panel as panel_module

        self._show_conversion()
        original = panel_module.convert_file

        def convert_then_press_stop(*args, **kwargs):
            out = original(*args, **kwargs)
            self.conv._request_stop()     # as if the user clicked Stop meanwhile
            return out

        panel_module.convert_file = convert_then_press_stop
        try:
            results = self.conv.convert_paths([self.first, self.second])
        finally:
            panel_module.convert_file = original
        self.assertEqual(len(results), 1)
        self.assertIn("Stopped by user after 1 of 2", self.conv._progress_log.toPlainText())
        self.assertFalse(self.conv._stop_button.isEnabled())

    def test_convert_current_image_writes_dat_and_plots(self):
        self._show_conversion()
        self.conv._write_current_check.setChecked(True)
        results = self.conv.convert_current()
        self.assertEqual(len(results), 1)
        expected = os.path.join(self.folder.name, "SAXS", "Averaged", "S00001.dat")
        self.assertEqual(os.path.normcase(results[0].output_path), os.path.normcase(expected))
        self.assertTrue(os.path.exists(expected))
        self.assertEqual(self.conv.plot.line_count, 1)
        data = np.loadtxt(expected, comments="#")
        # I(q) of a power law falls with q.
        self.assertGreater(data[1, 1], data[-1, 1])
        self.assertIn("not normalised", self.conv._result_label.text())

    def test_mask_and_sector_change_what_is_used(self):
        self._show_conversion()
        full = self.conv.convert_current()[0].profile.pixels.sum()
        self.conv._sector_check.setChecked(True)
        self.conv._sector_start_spin.setValue(0.0)
        self.conv._sector_end_spin.setValue(90.0)
        self.assertTrue(self.conv.canvas._overlays.get("sector"))
        quarter = self.conv.convert_current()[0].profile.pixels.sum()
        self.assertAlmostEqual(quarter / full, 0.25, delta=0.05)
        self.conv._sector_exclude_check.setChecked(True)
        rest = self.conv.convert_current()[0].profile.pixels.sum()
        self.assertAlmostEqual((quarter + rest) / full, 1.0, delta=0.02)

    def test_q_settings_validate(self):
        self._show_conversion()
        self.conv._mode_box.setCurrentText("Log")
        self.conv._auto_range_check.setChecked(False)
        self.conv._q_min_spin.setValue(0.0)
        self.assertIn("positive", self.conv._q_summary.text())
        self.assertIsNone(self.conv._plan)
        self.conv._q_min_spin.setValue(0.005)
        self.assertIn("points", self.conv._q_summary.text())

    def _q_limits(self, q_min, q_max):
        self.conv._auto_range_check.setChecked(False)
        self.conv._q_min_spin.setValue(q_min)
        self.conv._q_max_spin.setValue(q_max)

    def test_segmented_modes_show_defaults_and_live_point_counts(self):
        self._show_conversion()
        self._q_limits(0.005, 0.7)
        c = self.conv
        c._mode_box.setCurrentText("CombLinear")
        self.assertEqual([s.value() for s in c._comb_spins], [0.00025, 0.1, 0.0005, 0.35, 0.001])
        self.assertFalse(c._q_num_spin.isEnabled())
        self.assertEqual(c._q_num_spin.value(), len(c._plan.q_array))
        before = c._q_num_spin.value()
        c._comb_spins[0].setValue(0.0005)           # coarser first segment
        self.assertLess(c._q_num_spin.value(), before)
        self.assertEqual(c._q_num_spin.value(), len(c._plan.q_array))

        c._mode_box.setCurrentText("CombLogLinear")
        self.assertEqual([s.value() for s in c._comb_spins], [0.1, 100, 0.002, 0.35, 0.005])
        self.assertEqual(c._comb_labels[1].text(), "log points")
        self.assertEqual(c._comb_spins[1].decimals(), 0)

        c._mode_box.setCurrentText("3Log")
        self.assertEqual([s.value() for s in c._comb_spins], [100, 0.1, 100, 0.5, 50])
        self.assertEqual(c._q_num_spin.value(), 250)
        c._comb_spins[4].setValue(70)
        self.assertEqual(c._q_num_spin.value(), 270)
        self.assertTrue(np.all(np.diff(c._plan.q_array) > 0))

        # Back to CombLinear: its own edited value survived the detour.
        c._mode_box.setCurrentText("CombLinear")
        self.assertEqual(c._comb_spins[0].value(), 0.0005)

    def test_linear_points_are_not_overwritten_by_other_modes(self):
        self._show_conversion()
        self._q_limits(0.005, 0.7)
        c = self.conv
        c._mode_box.setCurrentText("Linear")
        c._q_num_spin.setValue(321)
        c._mode_box.setCurrentText("3Log")
        self.assertEqual(c._q_num_spin.value(), 250)
        c._mode_box.setCurrentText("Linear")
        self.assertEqual(c._q_num_spin.value(), 321)
        self.assertEqual(len(c._plan.q_array), 321)

    def test_load_mask_on_the_conversion_page(self):
        from pysaxsproc.conversion.masks import write_mask
        from pysaxsproc.io import read_setup_mat

        self._show_conversion()
        mask = np.ones(SAXS_SHAPE)
        mask[:20, :] = 0
        path = os.path.join(self.folder.name, "my_mask.bmp")
        write_mask(path, mask)
        self.assertTrue(self.conv.load_mask_file(path))
        np.testing.assert_array_equal(self.session.mask, mask)
        self.assertIn(f"{20 * SAXS_SHAPE[1]:,} masked pixels", self.conv._mask_label.text())
        # The Mask tab sees the same mask, and the conversion uses it.
        self.assertIn("masked pixels", self.mask_tab._summary_label.text())
        self.assertTrue(self.conv.canvas._overlays.get("unused"))
        # ... and Save setup writes it into the .mat.
        setup = os.path.join(self.folder.name, "saxssetup.mat")
        self.conv.save_setup_file(setup)
        np.testing.assert_array_equal(read_setup_mat(setup)[1]["mask"], mask)

        self.conv._on_clear_mask()
        self.assertIsNone(self.session.mask)
        self.assertIn("no mask", self.conv._mask_label.text())

    def test_wrong_size_mask_is_refused(self):
        from pysaxsproc.conversion.masks import write_mask
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        path = os.path.join(self.folder.name, "small.bmp")
        write_mask(path, np.ones((10, 10)))
        original = W.QMessageBox.warning
        W.QMessageBox.warning = staticmethod(lambda *a, **k: None)
        try:
            self.assertFalse(self.conv.load_mask_file(path))
        finally:
            W.QMessageBox.warning = original
        self.assertIsNone(self.session.mask)

    def test_maps_status_is_shown(self):
        self._show_conversion()
        self.assertIn("maps ready for 220 × 200 px", self.conv._maps_label.text())
        self.conv._mode_box.setCurrentText("Log")
        self.conv._auto_range_check.setChecked(False)
        self.conv._q_min_spin.setValue(0.0)
        self.assertIn("not ready", self.conv._maps_label.text())

    def test_show_maps_window(self):
        self._show_conversion()
        self.mask_tab.select_threshold()
        self.mask_tab.apply_selection(masked=True)
        window = self.conv.show_maps()
        self.assertTrue(window.isVisible())
        self.assertEqual(len(window.panel_titles), 6)
        self.assertIn("Mask on image", window.panel_titles[-1])
        self.assertIn("Current maps", window._source.text())

        setup = os.path.join(self.folder.name, "saxssetup.mat")
        self.conv.save_setup_file(setup)
        window = self.conv.show_setup_file_maps(setup)
        self.assertEqual(len(window.panel_titles), 5)
        self.assertNotIn("missing", window._source.text())
        window.close()

    @unittest.skipUnless(os.path.exists(os.path.join(
        os.path.dirname(__file__), "..", "..", "CMS_SAXS", "qCalDataExample.mat")),
        "MATLAB example not present")
    def test_stored_maps_of_a_matlab_file_flag_a_size_mismatch(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "CMS_SAXS",
                            "qCalDataExample.mat")
        window = self.conv.show_setup_file_maps(path)
        text = window._source.text()
        self.assertIn("qMap 487 × 619", text)
        self.assertIn("≠ image size", text)        # a 619×487 WAXS file vs this 220×200 image
        self.assertIn("cannot overlay", window.panel_stats[-1])
        window.close()

    def test_save_and_load_setup_round_trip(self):
        from pysaxsproc.app import MainWindow

        self._show_conversion()
        self.mask_tab.select_threshold()
        self.mask_tab.apply_selection(masked=True)
        self.conv._offset_spin.setValue(3.0)
        self.conv._abs_spin.setValue(2.5)
        path = os.path.join(self.folder.name, "saxssetup.mat")
        written = self.conv.save_setup_file(path)
        self.assertEqual(len(written), 3)

        other = MainWindow()
        try:
            self.assertTrue(other.conversion.load_setup_file(path))
            s, g = other.session.conversion, other.session.geometry
            self.assertEqual((g.beam_x, g.beam_y, g.sdd_mm), (100.5, 110.5, 1500.0))
            self.assertEqual((s.offset, s.abs_int_coeff), (3.0, 2.5))
            self.assertEqual(int((other.session.mask == 0).sum()), 10)
            self.assertEqual(other.conversion._offset_spin.value(), 3.0)
        finally:
            other.close()
            other.deleteLater()

    def test_absolute_calibration_from_last_profile(self):
        self._show_conversion()
        self.conv._abs_spin.setValue(3.0)
        self.conv.convert_current()
        self.conv._standard_box.setCurrentText("Water")
        self.assertEqual(self.conv._cal_q_min_spin.value(), 0.01)  # standard's default
        self.conv._cal_q_min_spin.setValue(0.0003)
        self.conv._cal_q_max_spin.setValue(0.003)
        lines_before = self.conv.plot.line_count
        result = self.conv.calibrate_from_last()
        self.assertIsNotNone(result)
        # The profile already included ×3, so the result is the total.
        self.assertAlmostEqual(result.coefficient, 3.0 * result.relative)
        self.assertAlmostEqual(self.session.conversion.abs_int_coeff, result.coefficient, places=5)
        self.assertEqual(self.conv.plot.line_count, lines_before + 2)

    def test_glassy_carbon_calibration_from_file(self):
        from pysaxsproc.conversion.absint import REFERENCE_GLASSY_CARBON, read_curve

        self._show_conversion()
        reference = read_curve(REFERENCE_GLASSY_CARBON)
        path = os.path.join(self.folder.name, "gc.dat")
        np.savetxt(path, np.column_stack([reference.q, reference.intensity / 4.0]),
                   header="q I", delimiter="\t")
        self.conv._standard_box.setCurrentText("Glassy Carbon")
        result = self.conv.calibrate_from_file(path)
        self.assertAlmostEqual(result.coefficient, 4.0, places=6)
        self.assertEqual(self.session.conversion.abs_int_standard, "Glassy Carbon")
        self.assertIn("Coefficient 4", self.conv._calibration_label.text())

    def test_batch_converts_files_and_reports_failures(self):
        self._show_conversion()
        bogus = os.path.join(self.folder.name, "SAXS", "broken.tif")
        with open(bogus, "wb") as handle:
            handle.write(b"not a tiff")
        results = self.conv.convert_paths([self.first, self.second, bogus])
        self.assertEqual(len(results), 2)
        np.testing.assert_allclose(
            results[1].scaled.intensity / results[0].scaled.intensity, 2.0, rtol=1e-5)
        self.assertIn("1 failed", self.conv._result_label.text())
        self.assertTrue(os.path.exists(
            os.path.join(self.folder.name, "SAXS", "Averaged", "S00002.dat")))



@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestHomeDirectory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        self.W = W
        self.settings_file = os.path.join(tempfile.mkdtemp(), "settings.ini")
        os.environ["PYSAXSPROC_SETTINGS"] = self.settings_file
        self.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.home, "SAXS"))
        self.windows = []
        self._patched = []

    def tearDown(self):
        for owner, name, original in self._patched:
            setattr(owner, name, original)
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.app.processEvents()
        os.environ["PYSAXSPROC_SETTINGS"] = os.path.join(_SETTINGS_DIR, "test_settings.ini")

    def _patch(self, owner, name, replacement):
        self._patched.append((owner, name, getattr(owner, name)))
        setattr(owner, name, staticmethod(replacement))

    def _window(self):
        from pysaxsproc.app import MainWindow

        window = MainWindow()
        self.windows.append(window)
        return window

    def test_open_folder_sets_saves_and_restores_home(self):
        window = self._window()
        self.assertEqual(window.session.home_directory, "")
        self._patch(self.W.QFileDialog, "getExistingDirectory", lambda *a, **k: self.home)
        window.viewer.browser.choose_directory()           # = File > Set Home Folder
        self.assertEqual(window.session.home_directory, os.path.normpath(self.home))
        self.assertTrue(os.path.exists(self.settings_file))

        relaunched = self._window()                         # next launch
        self.assertEqual(relaunched.session.home_directory, os.path.normpath(self.home))
        self.assertEqual(os.path.normcase(relaunched.viewer.browser.directory),
                         os.path.normcase(os.path.normpath(self.home)))

    def test_file_menu_has_set_home_folder(self):
        from pysaxsproc.app import MainWindow

        window = MainWindow()
        self.windows.append(window) if hasattr(self, "windows") else None
        file_menu = window.menuBar().actions()[0].menu()
        texts = [action.text() for action in file_menu.actions()]
        self.assertIn("Set &Home Folder…", texts)
        self.assertNotIn("Open &folder…", texts)
        window.close()

    def test_dialogs_start_in_the_home_folder(self):
        window = self._window()
        window.set_home_directory(self.home)
        starts = []

        def record(*args, **kwargs):
            starts.append(args[2])
            return ("", "")

        self._patch(self.W.QFileDialog, "getOpenFileName", record)
        self._patch(self.W.QFileDialog, "getSaveFileName", record)
        window.conversion._on_load_setup()
        window.conversion._on_load_mask()
        window.calibration._on_load_setup()
        window.calibration._on_load_refine_mask()
        window.viewer.open_file_dialog()
        window.conversion._on_save_setup()
        home = os.path.normcase(os.path.normpath(self.home))
        self.assertEqual(len(starts), 6)
        for start in starts:
            self.assertTrue(os.path.normcase(os.path.normpath(start)).startswith(home), start)

    def test_a_vanished_home_folder_is_ignored(self):
        from pysaxsproc.app import HOME_KEY, app_settings

        settings = app_settings()
        settings.setValue(HOME_KEY, os.path.join(self.home, "deleted"))
        settings.sync()
        window = self._window()
        self.assertEqual(window.session.home_directory, "")
        # No home and no image: dialogs open in the user's home folder, not in
        # the folder Python was started from.
        self.assertEqual(window.session.start_directory(), os.path.expanduser("~"))



@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestOneDTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from oned_data import make_folder
        from pysaxsproc.app import MainWindow

        self.root = tempfile.mkdtemp()
        self.log = make_folder(self.root)
        self.window = MainWindow()
        self.window.show()
        self.tab = self.window.oned
        self.window.tabs.setCurrentWidget(self.tab)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _append_shot(self, stem, scale=1.0):
        """A new shot arrives: its 1-D files are written and the Log gets a #Z line."""
        from oned_data import Q_SAXS, Q_WAXS, _write, truth

        _write(os.path.join(self.root, "SAXS", "Averaged", stem + ".dat"), Q_SAXS, truth(Q_SAXS, scale),
               0.01 * truth(Q_SAXS, scale))
        _write(os.path.join(self.root, "WAXS", "Averaged", "W" + stem[1:] + ".dat"), Q_WAXS,
               truth(Q_WAXS, scale), 0.004 * np.ones_like(Q_WAXS))
        with open(self.log, "a") as handle:
            handle.write(f"#Z {stem}.tif 1.0 Tue Mar 01 11:00:00 2022 extra\n")

    def test_update_list_adds_new_measurements_and_keeps_ticks(self):
        from pysaxsproc.oned.panel import ROLE_KEY

        self.assertFalse(self.tab._update_button.isEnabled())
        self.assertTrue(self.tab.load_log(self.log))
        self.assertTrue(self.tab._update_button.isEnabled())
        # tick the whole test239 measurement and one buffer shot; expand test239
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002", "Stest239_00028_00003",
                              "Sbuffer_00029_00001"])
        tops = {self.tab.tree.topLevelItem(i).data(0, ROLE_KEY): self.tab.tree.topLevelItem(i)
                for i in range(self.tab.tree.topLevelItemCount())}
        test_key = next(k for k in tops if "test239" in k)
        tops[test_key].setExpanded(True)
        self.tab.average_checked()
        averages_before = dict(self.tab.averages)
        self.assertEqual(self.tab.update_list(), (0, 0))
        self.assertIn("No new measurements", self.tab.messages.toPlainText())

        self._append_shot("Stest239_00028_00004")
        self._append_shot("Snewsample_00031_00001", 0.6)
        self.assertEqual(self.tab.update_list(), (1, 2))
        checked = self.tab.checked_shots()
        self.assertIn("Stest239_00028_00004", checked[test_key])     # whole measurement was ticked
        buffer_key = next(k for k in checked if "buffer" in k)
        self.assertEqual(checked[buffer_key], ["Sbuffer_00029_00001"])  # partial tick kept as it was
        self.assertFalse(any("newsample" in k for k in checked))        # a new measurement is not ticked
        tops = {self.tab.tree.topLevelItem(i).data(0, ROLE_KEY): self.tab.tree.topLevelItem(i)
                for i in range(self.tab.tree.topLevelItemCount())}
        self.assertTrue(tops[test_key].isExpanded())
        self.assertEqual(self.tab.tree.topLevelItemCount(), 4)
        self.assertEqual(self.tab.averages.keys(), averages_before.keys())  # averages kept
        self.assertIn("Stest239_00028_00004", self.tab.plotted)
        self.assertIn("1 new measurement(s), 2 new shot(s)", self.tab.messages.toPlainText())

    def test_auto_update_timer(self):
        self.assertTrue(self.tab.load_log(self.log))
        self.assertEqual(self.tab._auto_update_check.text(), "Auto-update (10 s)")
        self.tab._auto_update_check.setChecked(True)
        self.assertTrue(self.tab._auto_timer.isActive())
        self.assertEqual(self.tab._auto_timer.interval(), 10000)
        self._append_shot("Snewsample_00031_00001")
        self.tab._auto_timer.timeout.emit()                 # as if 10 s had passed
        self.assertEqual(self.tab.tree.topLevelItemCount(), 4)
        self.tab._auto_update_check.setChecked(False)
        self.assertFalse(self.tab._auto_timer.isActive())

    def test_update_list_for_an_opened_folder(self):
        folder = os.path.join(self.root, "SAXS", "Averaged")
        self.assertTrue(self.tab.load_folder(folder))
        before = sum(len(m.shots) for m in self.tab.measurements)
        self._append_shot("Snewsample_00031_00001")
        self.tab.update_list()
        self.assertEqual(sum(len(m.shots) for m in self.tab.measurements), before + 1)

    def test_ticking_a_measurement_redraws_once(self):
        """Qt ticks a measurement's shots one by one; the plot must be drawn
        once, not after every shot (1000 shots took ~2 minutes that way)."""
        from PyQt6 import QtCore as C

        self.tab.load_log(self.log)
        calls = []
        original = self.tab._redraw_once
        self.tab._redraw_once = lambda: (calls.append(1), original())[1]
        try:
            top = self.tab.tree.topLevelItem(0)
            self.assertGreaterEqual(top.childCount(), 3)
            top.setCheckState(0, C.Qt.CheckState.Checked)
            self.assertEqual(calls, [])                         # nothing drawn per shot
            self.app.processEvents()
            self.assertEqual(len(calls), 1)
            self.assertEqual(sum(1 for label in self.tab.plotted if label.startswith("S")), top.childCount())
            top.setCheckState(0, C.Qt.CheckState.Unchecked)
            self.app.processEvents()
            self.assertEqual(len(calls), 2)
            self.assertEqual(self.tab.plotted, {})
        finally:
            self.tab._redraw_once = original

    def test_stop_plotting_cancels_a_waiting_redraw(self):
        from PyQt6 import QtCore as C

        self.tab.load_log(self.log)
        self.tab.tree.topLevelItem(0).setCheckState(0, C.Qt.CheckState.Checked)
        self.assertTrue(self.tab._redraw_timer.isActive())
        self.tab.stop_plotting()
        self.app.processEvents()
        self.assertEqual(self.tab.plotted, {})                 # the waiting redraw did not run

    def test_stop_plotting_keeps_what_is_drawn(self):
        from pysaxsproc.oned import panel as oned_panel
        from pysaxsproc.viewer.qtcompat import QtCore

        self.assertTrue(self.tab.load_log(self.log))
        self.assertFalse(self.tab.stop_plot_button.isEnabled())
        saved = oned_panel.PLOT_EVENTS_INTERVAL_S
        oned_panel.PLOT_EVENTS_INTERVAL_S = 0.0       # process events at every curve
        try:
            QtCore.QTimer.singleShot(0, self.tab.stop_plotting)   # "click" Stop as soon as it can
            self.tab._check_all(True)
        finally:
            oned_panel.PLOT_EVENTS_INTERVAL_S = saved
        self.assertTrue(self.tab.plot_stopped)
        total = sum(len(stems) for stems in self.tab.checked_shots().values())
        self.assertLess(len(self.tab.plotted), total)
        self.assertIn("Plotting stopped", self.tab.messages.toPlainText())
        self.assertFalse(self.tab.stop_plot_button.isEnabled())
        # the next change of selection plots normally again
        self.tab._check_all(True)
        self.assertFalse(self.tab.plot_stopped)
        self.assertGreaterEqual(len(self.tab.plotted), total)

    def test_changing_the_selection_while_plotting_restarts_the_plot(self):
        from pysaxsproc.oned import panel as oned_panel
        from pysaxsproc.viewer.qtcompat import QtCore

        self.assertTrue(self.tab.load_log(self.log))
        first = self.tab.tree.topLevelItem(0)
        stem = first.child(0).data(0, oned_panel.ROLE_STEM)
        saved = oned_panel.PLOT_EVENTS_INTERVAL_S
        oned_panel.PLOT_EVENTS_INTERVAL_S = 0.0

        def narrow():                   # the user unticks everything but one shot
            self.tab._check_all(False)
            self.tab.set_checked([stem])

        try:
            QtCore.QTimer.singleShot(0, narrow)
            self.tab._check_all(True)
        finally:
            oned_panel.PLOT_EVENTS_INTERVAL_S = saved
        self.assertFalse(self.tab.plot_stopped)
        self.assertIn(stem, self.tab.plotted)
        self.assertTrue(all(label in (stem, "W" + stem[1:]) for label in self.tab.plotted))

    def test_log_builds_the_measurement_tree_and_default_folders(self):
        self.assertTrue(self.tab.load_log(self.log))
        self.assertEqual(self.tab.tree.topLevelItemCount(), 3)
        first = self.tab.tree.topLevelItem(0)
        self.assertEqual(first.childCount(), 3)
        self.assertIn("Tue Mar 01 10:00:00 2022", first.child(0).text(1))
        self.assertEqual(self.tab._folder_edits["saxs"].text(),
                         os.path.join(self.root, "SAXS", "Averaged"))
        self.assertEqual(self.tab._folder_edits["processed"].text(),
                         os.path.join(self.root, "Processed"))
        self.tab._filter_edit.setText("buffer")
        self.assertTrue(first.isHidden())
        self.assertIn("1 of 3", self.tab._count_label.text())

    def test_ticking_plots_saxs_and_waxs_and_picking_removes_an_outlier(self):
        from PyQt6 import QtCore as C

        self.tab.load_log(self.log)
        self.tab.tree.topLevelItem(0).setCheckState(0, C.Qt.CheckState.Checked)
        self.app.processEvents()                                # the plot is drawn once, after the ticks
        self.assertEqual(len(self.tab.plotted), 6)              # 3 SAXS + 3 WAXS
        self.assertIn("Wtest239_00028_00003", self.tab.plotted)
        self.tab._on_curve_picked("Wtest239_00028_00003")       # click the outlier's WAXS
        self.assertTrue(self.tab._untick_button.isEnabled())
        self.tab.untick_picked()
        self.assertNotIn("Stest239_00028_00003", self.tab.plotted)
        self.assertNotIn("Wtest239_00028_00003", self.tab.plotted)
        self.assertEqual(self.tab.checked_shots(),
                         {"Stest239_00028": ["Stest239_00028_00001", "Stest239_00028_00002"]})

    def test_average_without_the_outlier_and_merge(self):
        from oned_data import ALPHA, BETA, truth
        from pysaxsproc.oned import read_curve

        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002"])
        written = self.tab.average_checked()
        names = sorted(os.path.basename(p) for p in written)
        self.assertEqual(names, ["Stest239_00028.avg", "Wtest239_00028.avg"])
        saxs_avg = read_curve(os.path.join(self.root, "Processed", "Stest239_00028.avg"))
        np.testing.assert_allclose(saxs_avg.intensity, truth(saxs_avg.q), rtol=1e-6)
        self.assertEqual(saxs_avg.header["phd"], "100.500")     # mean of shots 1 and 2 only
        self.assertIn("Stest239_00028.avg", self.tab.plotted)

        self.tab.set_default_q_range()
        self.assertEqual((self.tab._q1_spin.value(), self.tab._q2_spin.value()), (0.6, 0.9))
        self.assertTrue(self.tab._fix_beta.isChecked())           # the default ...
        self.tab._fix_beta.setChecked(False)                      # ... but this data has beta
        merged_files = self.tab.merge_checked()
        self.assertEqual([os.path.basename(p) for p in merged_files], ["SWtest239_00028.dat"])
        merged = read_curve(merged_files[0])
        np.testing.assert_allclose(merged.intensity, truth(merged.q), rtol=2e-3)
        self.assertAlmostEqual(self.tab._alpha_spin.value(), ALPHA, places=2)
        self.assertAlmostEqual(self.tab._beta_spin.value(), BETA, places=3)
        log = os.path.join(self.root, "SWAXS", "Merged", "SWAXS_merging.txt")
        with open(log) as handle:
            self.assertIn("Stest239_00028	Wtest239_00028", handle.read())

    def test_pe_is_skipped_by_merge_and_folders_can_change(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Ppe_00030_00001"])
        self.assertEqual(len(self.tab.plotted), 1)
        self.assertEqual(self.tab.merge_checked(), [])
        self.assertIn("PE measurement", self.tab.messages.toPlainText())
        other = tempfile.mkdtemp()
        self.tab._folder_edits["processed"].setText(other)
        self.tab._on_folders_edited()
        self.tab.set_checked(["Ppe_00030_00001"], False)
        self.tab.set_checked(["Sbuffer_00029_00001"])
        written = self.tab.average_checked()
        self.assertEqual(os.path.dirname(written[0]), other)

    def test_data_folder_without_log_and_two_curve_merge(self):
        self.assertTrue(self.tab.load_folder(self.root))
        self.assertEqual(self.tab.tree.topLevelItemCount(), 3)
        self.tab.set_checked(["Stest239_00028_00001"])
        path = self.tab.merge_two_curves("Wtest239_00028_00001", "Stest239_00028_00001")
        self.assertTrue(path.endswith("Stest239_00028_00001_merged.dat"))   # low-q name
        self.assertIn("Stest239_00028_00001_merged", self.tab.plotted)
        self.assertTrue(self.tab.add_extra(path))


    def test_open_processed_folder_and_merge_averaged_saxs_and_waxs(self):
        from oned_data import truth
        from pysaxsproc.oned.panel import ROLE_KEY
        from pysaxsproc.oned import read_curve

        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002",
                              "Sbuffer_00029_00001", "Sbuffer_00029_00002"])
        self.tab.average_checked()
        processed = os.path.join(self.root, "Processed")
        with open(os.path.join(processed, "notes.txt"), "w") as handle:
            handle.write("0.1 1\n0.2 2\n")

        self.assertTrue(self.tab.load_folder(processed))
        keys = [self.tab.tree.topLevelItem(i).data(0, ROLE_KEY)
                for i in range(self.tab.tree.topLevelItemCount())]
        self.assertEqual(keys, ["notes.txt", "Sbuffer_00029.avg", "Stest239_00028.avg"])
        self.assertIn("5 files", self.tab._source_label.text())      # notes + 2 S + 2 W
        self.tab.set_checked(["Stest239_00028.avg"])
        self.assertEqual(sorted(self.tab.plotted), ["Stest239_00028.avg", "Wtest239_00028.avg"])
        self.tab._on_curve_picked("Wtest239_00028.avg")          # WAXS pick finds the row
        self.assertTrue(self.tab._untick_button.isEnabled())

        self.tab.set_default_q_range()
        self.tab._fix_beta.setChecked(False)                      # the synthetic data has beta
        written = self.tab.merge_checked()
        self.assertEqual(written, [os.path.join(self.root, "SWAXS", "Merged", "SWtest239_00028.dat")])
        merged = read_curve(written[0])
        np.testing.assert_allclose(merged.intensity, truth(merged.q), rtol=2e-3)

    # -- plot behaviour (legend, mouse) --------------------------------------

    def _click(self, label, button, offset_px=(0.0, 3.0)):
        """A mouse press near the middle of curve ``label`` (display coords)."""
        line = self.tab.plot.lines[label]
        xy = line.get_xydata()
        x, y = self.tab.plot.axes.transData.transform(xy[len(xy) // 2])

        class Event:
            pass

        event = Event()
        event.inaxes, event.button = self.tab.plot.axes, button
        event.x, event.y = x + offset_px[0], y + offset_px[1]
        self.tab.plot._on_press(event)

    def test_long_legend_does_not_shrink_the_plot(self):
        import warnings

        many = tempfile.mkdtemp()
        os.makedirs(os.path.join(many, "SAXS", "Averaged"))
        q = np.linspace(0.005, 0.9, 100)
        stems = [f"Slongsamplename_00028_{i:05d}" for i in range(1, 46)]
        for i, stem in enumerate(stems):
            np.savetxt(os.path.join(many, "SAXS", "Averaged", stem + ".dat"),
                       np.column_stack([q, (1 + 0.01 * i) / (1 + (q / 0.05) ** 3), 0.01 * q]))
        self.assertTrue(self.tab.load_folder(many))
        self.tab._legend_check.setChecked(False)
        self.tab.set_checked(stems)
        self.tab.plot.canvas.draw()
        without = self.tab.plot.axes.get_position().bounds
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            self.tab._legend_check.setChecked(True)
            self.tab.plot.canvas.draw()
        bounds = self.tab.plot.axes.get_position().bounds
        self.assertEqual(bounds[3], without[3])                          # height unchanged
        np.testing.assert_allclose(bounds, without, atol=1e-3)           # layout rounding only
        self.assertFalse(self.tab.plot.legend.get_in_layout())
        self.assertFalse([w for w in caught if "collapsed" in str(w.message)])
        texts = [t.get_text() for t in self.tab.plot.legend.get_texts()]
        self.assertLessEqual(len(texts), 40)
        self.assertEqual(len(texts), 40)
        self.assertEqual(texts[-1], "... and 6 more")                  # 45 shots: 39 + 6

    def test_legend_has_one_entry_per_shot(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002"])
        texts = [t.get_text() for t in self.tab.plot.legend.get_texts()]
        self.assertEqual(texts, ["Stest239_00028_00001", "Stest239_00028_00002"])
        self.assertEqual(len(self.tab.plotted), 4)          # WAXS still plotted

    def test_nearest_line_picks_the_closest_curve(self):
        from pysaxsproc.oned.panel import nearest_line

        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00003"])
        self.tab.plot.canvas.draw()
        line = self.tab.plot.lines["Stest239_00028_00003"]
        x, y = self.tab.plot.axes.transData.transform(line.get_xydata()[40])
        self.assertEqual(nearest_line(self.tab.plot.lines, x, y + 2), "Stest239_00028_00003")
        self.assertEqual(nearest_line(self.tab.plot.lines, x, y + 500), "")

    def test_right_click_removes_the_shot_saxs_and_waxs(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002",
                              "Stest239_00028_00003"])
        self.tab.plot.canvas.draw()
        self._click("Wtest239_00028_00003", button=3)     # right-click its WAXS curve
        self.assertNotIn("Stest239_00028_00003", self.tab.plotted)
        self.assertNotIn("Wtest239_00028_00003", self.tab.plotted)
        self.assertEqual(self.tab.checked_shots()["Stest239_00028"],
                         ["Stest239_00028_00001", "Stest239_00028_00002"])
        self._click("Stest239_00028_00001", button=1)     # left-click only identifies
        self.assertIn("Stest239_00028_00001", self.tab.plotted)
        self.assertIn("Stest239_00028_00002", self.tab.plotted)
        # Shots 1 and 2 hold identical data, so they lie on top of each other;
        # the click names the top one.
        self.assertIn(self.tab._picked, ("Stest239_00028_00001", "Stest239_00028_00002"))

    def test_right_click_removes_averages_and_extra_files_from_the_plot(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Sbuffer_00029_00001", "Sbuffer_00029_00002"])
        written = self.tab.average_checked()
        self.tab.add_extra(written[0])
        self.tab.plot.canvas.draw()
        self._click("Wbuffer_00029.avg", button=3, offset_px=(0, 0))
        self.assertNotIn("Wbuffer_00029.avg", self.tab.plotted)
        self.assertIn("Sbuffer_00029.avg", self.tab.plotted)
        self.assertTrue(os.path.exists(written[1]))         # file on disk untouched
        extra = [label for label in self.tab.plotted if label == "Sbuffer_00029"][0]
        self.tab.remove_curve(extra)
        self.assertEqual(self.tab.extras, [])

    def test_clicks_are_ignored_off_curves_and_in_zoom_mode(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001"])
        self.tab.plot.canvas.draw()
        self._click("Stest239_00028_00001", button=3, offset_px=(0, 400))   # far away
        self.assertIn("Stest239_00028_00001", self.tab.plotted)
        self.tab.plot.toolbar.zoom()                                         # zoom mode on
        self._click("Stest239_00028_00001", button=3)
        self.assertIn("Stest239_00028_00001", self.tab.plotted)
        self.tab.plot.toolbar.zoom()


    # -- zoom kept while choosing q1/q2; merge dialog ------------------------

    def _zoom_to_overlap(self):
        ax = self.tab.plot.axes
        self.tab.plot.canvas.draw()
        ax.set_xlim(0.55, 0.95)              # what the user does with the zoom tool
        ax.set_ylim(0.01, 0.05)
        return (ax.get_xlim(), ax.get_ylim())

    def test_changing_q1_q2_keeps_the_zoom(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001"])
        self.tab._show_q_check.setChecked(True)
        zoom = self._zoom_to_overlap()
        lines_before = dict(self.tab.plot.lines)
        self.tab._q1_spin.setValue(0.65)
        self.tab._q2_spin.setValue(0.85)
        ax = self.tab.plot.axes
        self.assertEqual((ax.get_xlim(), ax.get_ylim()), zoom)
        self.assertEqual(list(self.tab.plot.q_lines[0].get_xdata()), [0.65, 0.65])
        self.assertEqual(self.tab.plot.lines, lines_before)          # no redraw at all
        self.tab._show_q_check.setChecked(False)
        self.assertFalse(self.tab.plot.q_lines[0].get_visible())
        self.assertEqual((ax.get_xlim(), ax.get_ylim()), zoom)

    def test_redraws_keep_the_zoom_until_home_or_a_new_style(self):
        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001"])
        zoom = self._zoom_to_overlap()
        self.tab.set_checked(["Stest239_00028_00002"])                # a redraw
        ax = self.tab.plot.axes
        self.assertEqual((ax.get_xlim(), ax.get_ylim()), zoom)
        self.tab.plot.toolbar.home()                                  # Home: full view
        self.assertEqual((ax.get_xlim(), ax.get_ylim()), self.tab.plot._auto_view)
        self._zoom_to_overlap()
        self.tab._style_box.setCurrentText("linear")                  # new style: full view
        self.assertEqual((ax.get_xlim(), ax.get_ylim()), self.tab.plot._auto_view)

    def test_hidden_q_lines_do_not_stretch_the_view(self):
        self.tab.load_log(self.log)
        self.tab._show_waxs.setChecked(False)
        self.tab._q1_spin.setValue(2.0)                    # beyond the SAXS data (q <= 0.9)
        self.tab.set_checked(["Stest239_00028_00001"])
        self.assertLess(self.tab.plot.axes.get_xlim()[1], 1.5)

    def test_merge_dialog_select_all_and_pairs(self):
        from pysaxsproc.oned.panel import SELECTION_STYLE
        from pysaxsproc.viewer.qtcompat import QtCore as C
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        self.tab.load_log(self.log)
        self.tab.set_checked(["Stest239_00028_00001", "Stest239_00028_00002",
                              "Sbuffer_00029_00001"])
        self.tab.average_checked()
        self.tab._fix_beta.setChecked(False)

        def inspect_and_select_all():
            dialog = self.tab.merge_dialog
            listing = self.tab.merge_dialog_list
            self.assertEqual(listing.styleSheet(), SELECTION_STYLE)
            select_all = [b for b in dialog.findChildren(W.QPushButton) if b.text() == "Select all"][0]
            select_all.click()
            self.assertEqual(len(listing.selectedItems()), listing.count())
            dialog.reject()

        C.QTimer.singleShot(0, inspect_and_select_all)
        self.tab.merge_two_curves_dialog()

        labels = ["Stest239_00028.avg", "Wtest239_00028.avg", "Sbuffer_00029.avg",
                  "Wbuffer_00029.avg", "Stest239_00028_00001"]
        written = self.tab.merge_selected_curves(labels)
        self.assertEqual(sorted(os.path.basename(p) for p in written),
                         ["Sbuffer_00029_merged.dat", "Stest239_00028_merged.dat"])
        self.assertIn("No S/W twin, not merged: Stest239_00028_00001",
                      self.tab.messages.toPlainText())


    def test_merge_ticked_shots_individually(self):
        from oned_data import ALPHA, truth
        from pysaxsproc.oned import read_curve

        self.tab.load_log(self.log)
        shots = ["Stest239_00028_00001", "Stest239_00028_00002", "Sbuffer_00029_00001"]
        self.tab.set_checked(shots + ["Ppe_00030_00001"])
        self.tab.set_default_q_range()
        self.tab._fix_beta.setChecked(False)               # the synthetic data has beta
        written = self.tab.merge_checked_individually()
        merged_dir = os.path.join(self.root, "SWAXS", "Merged")
        self.assertEqual(sorted(written), sorted(
            os.path.join(merged_dir, "SW" + stem[1:] + ".dat") for stem in shots))
        merged = read_curve(os.path.join(merged_dir, "SWtest239_00028_00001.dat"))
        np.testing.assert_allclose(merged.intensity, truth(merged.q), rtol=2e-3)
        self.assertIn("PE measurement", self.tab.messages.toPlainText())
        self.assertIn("α over 3 shots", self.tab.messages.toPlainText())
        self.assertAlmostEqual(self.tab._alpha_spin.value(), ALPHA, places=2)
        with open(os.path.join(merged_dir, "SWAXS_merging.txt")) as handle:
            self.assertEqual(len(handle.read().splitlines()), 1 + 3)   # header + 3 shots
        # Plotted in the shot's own colour (not all black), on top of the shot.
        line = self.tab.plot.lines["SWtest239_00028_00001"]
        self.assertNotEqual(line.get_color(), "black")
        self.assertEqual(line.get_color(), self.tab.plot.lines["Stest239_00028_00001"].get_color())
        # Right-click removes it from the plot like other curves.
        self.tab.remove_curve("SWtest239_00028_00001")
        self.assertNotIn("SWtest239_00028_00001", self.tab.plotted)
        self.assertIn("Stest239_00028_00001", self.tab.plotted)

    def test_individual_merge_reports_missing_waxs(self):
        self.tab.load_log(self.log)
        os.remove(os.path.join(self.root, "WAXS", "Averaged", "Wbuffer_00029_00002.dat"))
        self.tab.set_checked(["Sbuffer_00029_00001", "Sbuffer_00029_00002"])
        written = self.tab.merge_checked_individually()
        self.assertEqual([os.path.basename(p) for p in written], ["SWbuffer_00029_00001.dat"])
        self.assertIn("Sbuffer_00029_00002: SAXS or WAXS file missing, skipped",
                      self.tab.messages.toPlainText())


    def test_messages_panel_keeps_a_coloured_history(self):
        from pysaxsproc.viewer.qtcompat import QtCore as C
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        box = self.tab.messages
        self.assertTrue(box.isReadOnly())
        self.assertEqual(box.parentWidget().title(), "Messages")
        self.assertGreaterEqual(box.minimumHeight(), 6 * box.fontMetrics().lineSpacing())
        self.assertTrue(box.textInteractionFlags() & C.Qt.TextInteractionFlag.TextSelectableByMouse)

        self.tab.load_log(self.log)
        os.remove(os.path.join(self.root, "WAXS", "Averaged", "Wbuffer_00029_00002.dat"))
        self.tab.set_checked(["Stest239_00028_00001", "Sbuffer_00029_00002",
                              "Ppe_00030_00001"])
        self.tab.average_checked()
        self.tab._q1_spin.setValue(0.89)                   # too narrow: the fit fails
        self.tab._q2_spin.setValue(0.895)
        self.tab.merge_checked_individually()

        text = box.toPlainText()
        self.assertIn("Average ticked shots", text)        # history: both runs kept,
        self.assertIn("Merge ticked shots individually", text)   # in order
        self.assertLess(text.index("Average ticked shots"), text.index("Merge ticked shots"))
        self.assertRegex(text, r"\d\d:\d\d:\d\d — Average ticked shots")
        html = box.toHtml()
        self.assertIn("#c86400", html)                     # orange: skipped / PE
        self.assertIn("#c8281e", html)                     # red: failed fit
        orange = html[html.index("#c86400"):][:200]
        self.assertTrue("PE measurement" in orange or "missing" in orange)

        clear = [b for b in box.parentWidget().findChildren(W.QPushButton) if b.text() == "Clear"][0]
        clear.click()
        self.assertEqual(box.toPlainText(), "")

    def test_messages_are_escaped(self):
        self.tab._report("Test", [("ok", "a <b>tag</b> & more")])
        self.assertIn("a <b>tag</b> & more", self.tab.messages.toPlainText())


@unittest.skipUnless(HAVE_GUI, "PyQt6/tifffile not installed")
class TestSubtractTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from pysaxsproc.app import MainWindow
        from pysaxsproc.oned import Curve, write_curve

        self.root = tempfile.mkdtemp()
        self.q = np.linspace(0.01, 0.5, 60)
        self.samples = []
        for index in range(3):
            path = os.path.join(self.root, f"sample{index}.dat")
            write_curve(path, Curve(self.q, 5.0 + index + self.q, np.full(60, 0.1), "s"), [])
            self.samples.append(path)
        self.background = os.path.join(self.root, "buffer.dat")
        write_curve(self.background, Curve(self.q, 4.0 + self.q, np.full(60, 0.1), "b"), [])
        self.window = MainWindow()
        self.window.show()
        self.tab = self.window.subtract
        self.window.tabs.setCurrentWidget(self.tab)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_load_pairs_plot_and_save(self):
        from pysaxsproc.oned import read_curve

        self.assertEqual(self.tab.load_samples(self.samples), 3)
        self.tab.set_background_for_all(self.background)
        self.assertEqual(self.tab.active_rows(), [0, 1, 2])
        kinds = [label for label in self.tab.plotted]
        self.assertEqual(len(kinds), 9)  # sample, background, subtracted per row
        self.tab.alpha_spins[1].setValue(0.5)
        self.tab.beta_spins[1].setValue(0.25)
        written = self.tab.save_all()
        self.assertEqual(len(written), 3)
        self.assertEqual(written[1], os.path.join(self.root, "sample1_bsub.dat"))
        result = read_curve(written[1])
        np.testing.assert_allclose(result.intensity, 6.0 + self.q - 0.5 * (4.0 + self.q) - 0.25,
                                   rtol=1e-5)
        with open(written[1], encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("sample1.dat", text)
        self.assertIn("buffer.dat", text)
        self.assertIn("alpha : 0.500000", text)
        self.assertIn("beta : 0.25", text)
        self.assertIn("sample1_bsub.dat", self.tab.messages.toPlainText())

    def test_output_folder_and_untick(self):
        out = tempfile.mkdtemp()
        self.tab.load_samples(self.samples[:2])
        self.tab.set_background_for_all(self.background)
        self.tab._folder_edit.setText(out)
        self.tab._on_curve_remove("[1] anything")
        self.assertEqual(self.tab.active_rows(), [1])
        written = self.tab.save_all()
        self.assertEqual(written, [os.path.join(out, "sample1_bsub.dat")])

    def test_scaled_background_only_for_one_pair_and_slider(self):
        self.tab.load_samples(self.samples[:1])
        self.tab.set_background_for_all(self.background)
        self.tab.table.selectRow(0)
        self.assertTrue(self.tab._show_scaled.isEnabled())
        self.tab._show_scaled.setChecked(True)
        self.assertTrue(any("×" in label for label in self.tab.plotted))
        self.tab.slider.setValue(self.tab.slider.maximum())
        self.assertAlmostEqual(self.tab.alpha(0), 1.2)
        self.tab.load_samples(self.samples[1:2])
        self.tab.set_background_for_all(self.background)
        self.assertFalse(self.tab._show_scaled.isEnabled())
        self.assertFalse(any("×" in label for label in self.tab.plotted))

    def test_alpha_scale_labels_sit_under_the_handle(self):
        from pysaxsproc.oned.subtract_panel import SLIDER_LABELS, SliderScale
        from pysaxsproc.viewer.qtcompat import QtCore, QtWidgets

        self.window.resize(1400, 900)
        self.app.processEvents()
        slider, scale = self.tab.slider, self.tab.slider_scale
        positions = scale.label_positions()
        self.assertEqual([text for _x, text in positions], [f"{v:.1f}" for v in SLIDER_LABELS])
        for (x, _text), (value, _label) in zip(positions, scale.labels):
            slider.setValue(value)
            option = SliderScale.style_option(slider)
            handle = slider.style().subControlRect(QtWidgets.QStyle.ComplexControl.CC_Slider, option,
                                                   QtWidgets.QStyle.SubControl.SC_SliderHandle, slider)
            centre = slider.mapToGlobal(handle.center()).x() - scale.mapToGlobal(QtCore.QPoint(0, 0)).x()
            self.assertLessEqual(abs(x - centre), 1.0)
        self.assertEqual(slider.tickPosition(), QtWidgets.QSlider.TickPosition.TicksBelow)

    def test_save_with_nothing_warns_and_too_many_samples(self):
        self.assertEqual(self.tab.save_all(), [])
        self.assertIn("No row", self.tab.messages.toPlainText())
        from pysaxsproc.oned.subtract_panel import MAX_PAIRS

        self.assertEqual(MAX_PAIRS, 20)
        self.assertEqual(self.tab.table.rowCount(), 20)
        self.assertEqual(self.tab.load_samples(self.samples * 7), 20)
        self.assertIn("not loaded", self.tab.messages.toPlainText())
        self.tab.clear_all()
        self.assertEqual(self.tab.active_rows(), [])


@unittest.skipUnless(HAVE_GUI, "PyQt6/tifffile not installed")
class TestBatchTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        sys.path.insert(0, os.path.dirname(__file__))
        from batch_data import make_series
        from pysaxsproc.app import MainWindow

        self.root = make_series(tempfile.mkdtemp())
        self.window = MainWindow()
        self.window.show()
        self.tab = self.window.batch
        self.window.tabs.setCurrentWidget(self.tab)
        self.tab.set_root(self.root)
        self.tab.guinier_check.setChecked(False)
        self.tab.pddf_check.setChecked(False)
        self.tab.report_edit.setText("gui.docx")
        self.app.processEvents()

    def tearDown(self):
        self.tab.wait()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_default_folders_and_sequence_label(self):
        self.assertEqual(self.tab.saxs_edit.text(), os.path.join(self.root, "SAXS", "Averaged"))
        self.assertEqual(self.tab.processed_edit.text(), os.path.join(self.root, "Processed"))
        self.tab.serials_edit.setText("1:3;5")
        self.assertIn("4 serial(s): 1, 2, 3, 5", self.tab.sequence_label.text())
        self.tab.serials_edit.setText("1-x")
        self.assertIn("cannot read", self.tab.sequence_label.text())
        self.assertAlmostEqual(self.tab.settings().pddf_q_max, 0.35)
        self.tab.pddf_qmax_spin.setValue(0.3)
        self.assertAlmostEqual(self.tab.settings().pddf_q_max, 0.3)

    def test_preview_lists_roles_and_backgrounds(self):
        self.tab.serials_edit.setText("2, 1-5")
        rows = self.tab.preview()
        self.assertEqual([r[2] for r in rows], ["sample", "background", "sample", "background", "sample"])
        self.assertEqual(rows[0][5], "(none)")
        self.assertEqual(rows[2][5], "Sbuf1_00001")
        self.assertEqual(self.tab.table.rowCount(), 5)
        self.assertIn("no background before it", self.tab.messages.toPlainText())

    def test_run_fills_table_figures_and_report(self):
        self.tab.serials_edit.setText("1-5")
        self.assertTrue(self.tab.start())
        self.assertTrue(self.tab.wait())
        self.assertEqual(self.tab.table.rowCount(), 5)
        self.assertEqual(self.tab.table.item(1, 4).text(), "3")       # outlier serial2
        self.assertEqual(self.tab.table.item(4, 5).text(), "Sbkg2_00004")
        # followed the run: the last serial is shown
        self.assertEqual(self.tab.table.currentRow(), 4)
        self.assertTrue(self.tab.figure_label.path.endswith("SbsaC_00005_avg.png"))
        self.assertTrue(self.tab.figure_window.isVisible())         # opened for the first sample
        self.assertTrue(self.tab.figure_window.subtraction.path.endswith("SbsaC_00005_bsub.png"))
        self.tab.table.selectRow(1)
        self.app.processEvents()
        self.assertEqual(self.tab.figure_box.count(), 2)            # SAXS and WAXS averaging, in the tab
        self.assertTrue(self.tab.figure_label.path.endswith("SlysA_00002_avg.png"))
        self.assertTrue(self.tab.figure_window.subtraction.path.endswith("SlysA_00002_bsub.png"))
        self.assertEqual(self.tab.figure_window.analysis.path, "")  # ATSAS off in this test
        self.tab.table.selectRow(0)                                  # a background: no subtraction
        self.app.processEvents()
        self.assertEqual(self.tab.figure_window.subtraction.path, "")
        report = os.path.join(self.root, "Processed", "gui.docx")
        self.assertEqual(self.tab.last_run.report_path, report)
        self.assertTrue(os.path.isfile(report))
        self.assertIn("Batch finished", self.tab.messages.toPlainText())
        self.assertTrue(self.tab.run_button.isEnabled())

    def test_closed_figure_window_is_not_reopened_and_follow_off(self):
        self.tab.figure_window.show()
        self.tab.figure_window.close()
        self.tab.follow_check.setChecked(False)
        self.tab._window_closed_by_user = True
        self.tab.serials_edit.setText("1,2")
        self.tab.start()
        self.tab._window_closed_by_user = True       # start() resets it; the user closes it again
        self.tab.wait()
        self.assertFalse(self.tab.figure_window.isVisible())
        self.assertEqual(self.tab.table.currentRow(), 0)              # not following: first row only
        self.tab.show_figure_window()
        self.assertTrue(self.tab.figure_window.isVisible())
        self.tab.figure_window.close()

    def test_figures_and_parallel_options(self):
        settings = self.tab.settings()
        self.assertTrue(settings.save_figures)
        self.assertEqual(settings.workers, 1)
        self.assertFalse(self.tab.workers_spin.isEnabled())
        self.tab.figures_check.setChecked(False)
        self.tab.parallel_check.setChecked(True)
        self.assertTrue(self.tab.workers_spin.isEnabled())
        self.tab.workers_spin.setValue(2)
        settings = self.tab.settings()
        self.assertFalse(settings.save_figures)
        self.assertEqual(settings.workers, 2)
        self.tab.serials_edit.setText("1-5")
        self.assertTrue(self.tab.start())
        self.tab.wait()
        self.assertEqual(self.tab.table.rowCount(), 5)
        text = self.tab.messages.toPlainText()
        self.assertIn("with 2 worker processes", text)
        self.assertIn("Figures were not saved", text)
        self.assertFalse(self.tab.figure_window.isVisible())       # nothing to show

    def test_bad_inputs_are_reported(self):
        self.tab.serials_edit.setText("")
        self.assertFalse(self.tab.start())
        self.tab.serials_edit.setText("1")
        self.tab.saxs_edit.setText(os.path.join(self.root, "nowhere"))
        self.assertFalse(self.tab.start())
        self.assertIn("SAXS folder not found", self.tab.messages.toPlainText())
        self.tab.atsas_edit.setText(os.path.join(self.root, "noatsas"))
        self.assertFalse(self.tab.test_atsas())
        self.assertIn("not found", self.tab.messages.toPlainText())

    def test_missing_atsas_skips_analysis_but_runs(self):
        self.tab.guinier_check.setChecked(True)
        self.tab.atsas_edit.setText(os.path.join(self.root, "noatsas"))
        self.tab.serials_edit.setText("1,2")
        self.assertTrue(self.tab.start())
        self.tab.wait()
        self.assertIn("Guinier and P(r) are skipped", self.tab.messages.toPlainText())
        self.assertEqual(self.tab.table.rowCount(), 2)


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestStackBrowsing(unittest.TestCase):
    """Browse the 2-D frames of one HDF5 file (SAXSimageviewer's < > buttons)."""

    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        import h5py

        from pysaxsproc.app import MainWindow

        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "stack_00001.h5")
        frames = np.stack([np.full((20, 30), k + 1.0) for k in range(6)])
        with h5py.File(self.path, "w") as handle:
            handle.create_dataset("entry/data/data", data=frames)
        self.window = MainWindow()
        self.window.show()
        self.viewer = self.window.viewer
        self.viewer.open_path(self.path)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_frame_bar_and_status(self):
        v = self.viewer
        self.assertEqual(self.window.frame_status.text(), "Frame index = 1/6")
        self.assertEqual(v._frame_count_label.text(), "/ 6")
        self.assertFalse(v.previous_frame_button.isEnabled())
        self.assertFalse(v.first_frame_button.isEnabled())
        self.assertTrue(v.next_frame_button.isEnabled())
        v.next_frame_button.click()
        self.assertEqual(self.window.session.frame_index, 1)
        self.assertEqual(self.window.frame_status.text(), "Frame index = 2/6")
        self.assertEqual(float(self.window.session.current_frame()[0, 0]), 2.0)
        v.last_frame_button.click()
        self.assertEqual(self.window.frame_status.text(), "Frame index = 6/6")
        self.assertFalse(v.next_frame_button.isEnabled())
        v.step_frame(1)                                   # stays at the end
        self.assertEqual(self.window.session.frame_index, 5)
        v._frame_spin.setValue(4)                         # typed frame number
        self.assertEqual(self.window.session.frame_index, 3)
        self.assertEqual(v._frame_slider.value(), 3)      # side slider follows
        v.previous_frame_button.click()
        v.first_frame_button.click()
        self.assertEqual(self.window.frame_status.text(), "Frame index = 1/6")

    def test_play_steps_and_stops_at_the_end(self):
        v = self.viewer
        v.toggle_play()
        self.assertTrue(v._play_timer.isActive())
        for _ in range(10):
            v._on_play_tick()
        self.assertEqual(self.window.session.frame_index, 5)
        self.assertFalse(v._play_timer.isActive())
        v.toggle_play()                                   # from the end: starts again at frame 1
        self.assertEqual(self.window.session.frame_index, 0)
        self.assertTrue(v._play_timer.isActive())
        v.open_path(os.path.join(os.path.dirname(__file__), "..", "testdata", "synthetic_rings.tif"))
        self.app.processEvents()                          # another image stops play
        self.assertFalse(v._play_timer.isActive())

    def test_navigate_menu_has_frame_shortcuts(self):
        navigate = self.window.menuBar().actions()[1].menu()
        shortcuts = {action.text(): action.shortcut().toString() for action in navigate.actions()}
        self.assertEqual(shortcuts["Next &frame (in a stack)"], "PgDown")
        self.assertEqual(shortcuts["Previous f&rame (in a stack)"], "PgUp")
        [a for a in navigate.actions() if a.text().startswith("Next &frame")][0].trigger()
        self.assertEqual(self.window.session.frame_index, 1)

    def test_single_image_disables_the_bar(self):
        tif = os.path.join(os.path.dirname(__file__), "..", "testdata", "synthetic_rings.tif")
        self.viewer.open_path(tif)
        self.assertEqual(self.window.frame_status.text(), "Frame index = 1/1")
        self.assertFalse(self.viewer.next_frame_button.isEnabled())
        self.assertFalse(self.viewer.play_button.isEnabled())


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestCanvasZoomPan(unittest.TestCase):
    """Easy zoom / pan / full image on every image page (ImageCanvas)."""

    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from pysaxsproc.viewer.canvas import ImageCanvas

        self.canvas = ImageCanvas()
        self.canvas.resize(700, 600)
        self.canvas.show()
        self.canvas.set_image(np.random.default_rng(0).random((200, 300)) + 1)
        self.canvas.reset_view()
        self.canvas._canvas.draw()
        self.app.processEvents()
        self.full = self.canvas.full_view()

    def tearDown(self):
        self.canvas.close()
        self.canvas.deleteLater()
        self.app.processEvents()

    def width(self):
        view = self.canvas.view
        return view[1] - view[0]

    def mouse(self, kind, x, y, button, **extra):
        from matplotlib.backend_bases import MouseEvent

        px, py = self.canvas._axes.transData.transform((x, y))
        event = MouseEvent(kind, self.canvas._canvas, px, py, button=button, **extra)
        self.canvas._canvas.callbacks.process(kind, event)

    def key(self, name):
        from matplotlib.backend_bases import KeyEvent

        self.canvas._canvas.callbacks.process("key_press_event",
                                              KeyEvent("key_press_event", self.canvas._canvas, name))

    def test_xy_readout_is_top_right_and_buttons_stay_put(self):
        self.assertFalse(self.canvas.toolbar.coordinates)
        before = self.canvas.back_button.mapTo(self.canvas, self.canvas.back_button.rect().topLeft())
        self.mouse("motion_notify_event", 150.3, 100.7, None)
        self.app.processEvents()
        text = self.canvas.coordinates_label.text()
        self.assertEqual(text, "(x, y) = (150.3, 100.7)   [0.2756]")
        self.canvas.toolbar.set_message("x=12345.678 y=98765.432  [1234567]  long text")
        self.app.processEvents()
        after = self.canvas.back_button.mapTo(self.canvas, self.canvas.back_button.rect().topLeft())
        self.assertEqual(before, after)
        label = self.canvas.coordinates_label
        right = label.mapTo(self.canvas, label.rect().topRight()).x()
        self.assertGreaterEqual(right, self.canvas.width() - 3)   # flush with the right edge

    def test_buttons_zoom_full_and_back(self):
        c = self.canvas
        c.zoom_in_button.click()
        c.zoom_in_button.click()
        self.assertAlmostEqual(self.width(), 300 / 1.5 ** 2, places=6)
        c.zoom_out_button.click()
        self.assertAlmostEqual(self.width(), 300 / 1.5, places=6)
        c.back_button.click()                              # back to the 2x-zoomed view
        self.assertAlmostEqual(self.width(), 300 / 1.5 ** 2, places=6)
        c.full_button.click()
        self.assertEqual(c.view, self.full)
        for _ in range(5):
            c.zoom_out_button.click()                      # never past the full image
        self.assertEqual(c.view, self.full)

    def test_toolbar_home_means_full_image(self):
        self.canvas.zoom(0.2)
        self.canvas.toolbar.home()
        self.assertEqual(self.canvas.view, self.full)

    def test_wheel_zoom_out_ends_on_the_full_image(self):
        for _ in range(4):
            self.mouse("scroll_event", 150, 100, "up", step=1)
        self.assertLess(self.width(), 300)
        for _ in range(30):
            self.mouse("scroll_event", 150, 100, "down", step=-1)
        self.assertEqual(self.canvas.view, self.full)

    def test_middle_click_full_and_middle_drag_pans(self):
        c = self.canvas
        c.zoom(0.5)
        before = c.view
        self.mouse("button_press_event", 150, 100, 2)
        self.mouse("motion_notify_event", 170, 100, 2)
        self.mouse("button_release_event", 170, 100, 2)
        after = c.view
        self.assertAlmostEqual(after[1] - after[0], before[1] - before[0], places=6)   # same zoom
        self.assertAlmostEqual(after[0], before[0] - 20, delta=0.5)                   # moved
        self.mouse("button_press_event", 150, 100, 2)
        self.mouse("button_release_event", 150, 100, 2)                              # a click
        self.assertEqual(c.view, self.full)

    def test_keys(self):
        c = self.canvas
        self.key("+")
        self.assertAlmostEqual(self.width(), 300 / 1.5, places=6)
        left = c.view[0]
        self.key("right")
        self.assertAlmostEqual(c.view[0], left + 0.1 * 200, places=6)
        self.key("backspace")
        self.assertAlmostEqual(c.view[0], left, places=6)
        self.key("-")
        self.key("f")
        self.assertEqual(c.view, self.full)

    def test_escape_and_view_buttons_leave_the_toolbar_mode(self):
        c = self.canvas
        c.toolbar.zoom()                                   # the magnifier is on: clicks go to it
        self.assertTrue(c._toolbar_busy())
        self.key("escape")
        self.assertFalse(c._toolbar_busy())
        c.toolbar.pan()
        c.full_button.click()
        self.assertFalse(c._toolbar_busy())

    def test_left_click_still_picks_a_pixel(self):
        picked = []
        self.canvas.pixel_clicked.connect(lambda x, y: picked.append((x, y)))
        self.mouse("button_press_event", 120, 80, 1)
        self.mouse("button_release_event", 120, 80, 1)
        self.assertEqual(len(picked), 1)
        self.assertAlmostEqual(picked[0][0], 120, places=3)

    def test_every_image_page_has_the_view_buttons(self):
        from pysaxsproc.app import MainWindow

        window = MainWindow()
        for panel in (window.viewer, window.calibration, window.mask, window.conversion):
            self.assertTrue(hasattr(panel.canvas, "full_button"), type(panel).__name__)
        window.close()


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestBlueButtons(unittest.TestCase):
    def test_button_text_is_blue_and_grey_when_disabled(self):
        from pysaxsproc.app import BUTTON_DISABLED_COLOUR, BUTTON_TEXT_COLOUR, MainWindow, apply_button_style
        from pysaxsproc.viewer.qtcompat import QtGui
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        app = W.QApplication.instance() or W.QApplication([])
        original = app.styleSheet()
        try:
            apply_button_style(app)
            apply_button_style(app)                         # applying twice adds nothing
            self.assertEqual(app.styleSheet().count("QPushButton, QToolButton"), 1)
            window = MainWindow()
            role = QtGui.QPalette.ColorRole.ButtonText
            for button in (window.batch.run_button, window.viewer.canvas.full_button,
                           window.subtract.findChildren(W.QPushButton)[0]):
                button.ensurePolished()
                self.assertEqual(button.palette().color(role).name(), BUTTON_TEXT_COLOUR)
                self.assertTrue(button.font().bold())
            disabled = window.oned.stop_plot_button          # off until a plot runs
            self.assertFalse(disabled.isEnabled())
            disabled.ensurePolished()
            self.assertEqual(disabled.palette().color(role).name(), BUTTON_DISABLED_COLOUR)
            window.close()
        finally:
            app.setStyleSheet(original)

    def test_mask_toggles_are_blue_and_white_when_selected(self):
        from pysaxsproc.app import BUTTON_TEXT_COLOUR
        from pysaxsproc.conversion.mask_panel import TOGGLE_STYLE

        self.assertIn(f"color: {BUTTON_TEXT_COLOUR}", TOGGLE_STYLE)
        self.assertIn("font-weight: bold", TOGGLE_STYLE)
        self.assertIn("QPushButton:checked { background: #2a6fdb; color: white;", TOGGLE_STYLE)


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestViewerFileList(unittest.TestCase):
    """Image Viewer file list: newest first by default, Update list, auto-update."""

    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        from pysaxsproc.viewer.browser import FileBrowser

        self.tmpdir = tempfile.mkdtemp()
        for name, mtime in (("a.tif", 1000), ("c.tif", 3000), ("b.tif", 2000)):
            self._write(name, mtime)
        self.browser = FileBrowser()
        self.messages = []
        self.browser.list_updated.connect(self.messages.append)
        self.browser.set_root(self.tmpdir)

    def tearDown(self):
        self.browser.deleteLater()
        self.app.processEvents()

    def _write(self, name, mtime):
        path = os.path.join(self.tmpdir, name)
        open(path, "w").close()
        os.utime(path, (mtime, mtime))

    def test_default_is_time_descending(self):
        self.assertEqual(self.browser._sort.currentData(), "time")
        self.assertTrue(self.browser._reverse.isChecked())
        self.assertEqual(self.browser._reverse.text(), "↓")
        self.assertEqual(self.browser.file_names(), ["c.tif", "b.tif", "a.tif"])

    def test_update_list_finds_new_files_and_keeps_selection(self):
        self.browser.select_path(os.path.join(self.tmpdir, "b.tif"))
        self._write("d.tif", 4000)
        self._write("e.tif", 5000)
        self.assertEqual(self.browser.file_names(), ["c.tif", "b.tif", "a.tif"])
        self.assertEqual(self.browser.update_list(), 2)
        self.assertEqual(self.browser.file_names(), ["e.tif", "d.tif", "c.tif", "b.tif", "a.tif"])
        self.assertEqual(self.browser._files.currentItem().text(), "b.tif")
        self.assertEqual(self.messages[-1], "2 new files.")
        self.assertEqual(self.browser.update_list(), 0)
        self.assertEqual(self.messages[-1], "No new files.")

    def test_update_list_finds_new_subfolders(self):
        os.mkdir(os.path.join(self.tmpdir, "WAXS"))
        self.browser.update_list()
        self.assertEqual(self.browser._folders.count(), 1)

    def test_auto_update(self):
        from pysaxsproc.viewer.browser import AUTO_UPDATE_INTERVAL_S

        self.assertEqual(AUTO_UPDATE_INTERVAL_S, 10)
        self.assertFalse(self.browser.auto_update_check.isChecked())
        self.browser.auto_update_check.setChecked(True)
        self.assertTrue(self.browser._auto_timer.isActive())
        self.assertEqual(self.browser._auto_timer.interval(), 10_000)
        self._write("d.tif", 4000)
        self.browser._auto_timer.timeout.emit()
        self.assertEqual(self.browser.file_names()[0], "d.tif")
        self.assertEqual(self.messages, ["1 new file."])
        self.browser._auto_timer.timeout.emit()      # nothing new: stays quiet
        self.assertEqual(self.messages, ["1 new file."])
        self.browser.auto_update_check.setChecked(False)
        self.assertFalse(self.browser._auto_timer.isActive())

    def test_unchanged_list_is_not_rebuilt(self):
        first = self.browser._files.item(0)
        self.browser.update_list()
        self.assertIs(self.browser._files.item(0), first)


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestViewerSetupGeometry(unittest.TestCase):
    """Image Viewer > Setup Geometry: load a setup, edit it, q_y / q_z axes."""

    @classmethod
    def setUpClass(cls):
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        import tifffile

        from pysaxsproc.app import MainWindow

        self.tmpdir = tempfile.mkdtemp()
        self.image = os.path.join(self.tmpdir, "frame.tif")
        tifffile.imwrite(self.image, np.ones((200, 300), dtype=np.float32))
        self.window = MainWindow()
        self.window.show()
        self.viewer = self.window.viewer
        self.geometry = self.viewer._session.geometry
        self.geometry.beam_x = self.geometry.beam_y = 0.0      # no setup yet
        self.viewer.open_path(self.image)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _setup_file(self, name, fields):
        from scipy.io import savemat

        path = os.path.join(self.tmpdir, name)
        savemat(path, {"saxs": fields})
        return path

    def test_load_qcalibration_setup_shows_values_and_q_axes(self):
        self.assertFalse(self.viewer.canvas.q_axes_shown)          # no beam centre yet
        path = self._setup_file("setup.mat", {
            "BeamXY": np.array([150.5, 60.25]), "SDD": 2500.0, "yaw": 1.5,
            "eng": 12.0, "pSize": 0.172,
        })
        self.assertTrue(self.viewer.load_setup_file(path))
        spins = self.viewer._setup_spins
        self.assertEqual(spins["beam_x"].value(), 150.5)
        self.assertEqual(spins["beam_y"].value(), 60.25)
        self.assertEqual(spins["sdd_mm"].value(), 2500.0)
        self.assertEqual(spins["yaw_deg"].value(), 1.5)
        self.assertEqual(spins["incident_angle_deg"].value(), 0.0)  # default
        self.assertEqual(spins["energy_kev"].value(), 12.0)
        self.assertTrue(self.viewer.canvas.q_axes_shown)
        axes = self.viewer.canvas._axes
        self.assertEqual(axes.xaxis.get_ticks_position(), "top")    # pixels top / right
        self.assertEqual(axes.yaxis.get_ticks_position(), "right")

    def test_experiment_setup_file_with_center_and_ai(self):
        path = self._setup_file("gisaxs.mat", {
            "center": np.array([100.0, 20.0]), "SDD": 1800.0, "xeng": 10.0,
            "psize": 0.172, "ai": 0.15,
        })
        self.assertTrue(self.viewer.load_setup_file(path))
        self.assertEqual((self.geometry.beam_x, self.geometry.beam_y), (100.0, 20.0))
        self.assertAlmostEqual(self.geometry.energy_kev, 10.0)
        self.assertAlmostEqual(self.viewer._setup_spins["incident_angle_deg"].value(), 0.15)

    def test_values_are_read_only_until_edit_is_ticked(self):
        spin = self.viewer._setup_spins["sdd_mm"]
        self.assertTrue(spin.isReadOnly())
        self.viewer.setup_edit_check.setChecked(True)
        self.assertFalse(spin.isReadOnly())
        self.viewer.load_setup_file(self._setup_file("s.mat", {
            "BeamXY": np.array([150.0, 60.0]), "SDD": 2500.0, "eng": 12.0, "pSize": 0.172}))
        before = self.viewer.canvas._q_axes
        spin.setValue(3000.0)                                    # = typed + Enter
        self.assertEqual(self.geometry.sdd_mm, 3000.0)           # shared geometry
        self.assertNotEqual(self.viewer.canvas._q_axes, before)  # axes follow
        self.assertAlmostEqual(self.viewer.canvas._q_axes.sdd_px, 3000.0 / 0.172)
        self.viewer._setup_spins["incident_angle_deg"].setValue(0.2)
        self.assertEqual(self.viewer.canvas._q_axes.alpha_i_deg, 0.2)
        self.viewer.setup_edit_check.setChecked(False)
        self.assertTrue(spin.isReadOnly())

    def test_detector_preset_alone_shows_no_q_axes(self):
        from pysaxsproc.model import EVENT_GEOMETRY_CHANGED

        self.geometry.apply_detector_preset("Pilatus300K")       # what image-size detection does
        self.viewer._session.notify(EVENT_GEOMETRY_CHANGED)
        self.assertFalse(self.viewer.canvas.q_axes_shown)
        self.geometry.beam_x += 3.0                              # calibrated / edited
        self.viewer._session.notify(EVENT_GEOMETRY_CHANGED)
        self.assertTrue(self.viewer.canvas.q_axes_shown)

    def test_q_axes_can_be_turned_off(self):
        self.viewer.load_setup_file(self._setup_file("s.mat", {
            "BeamXY": np.array([150.0, 60.0]), "SDD": 2500.0, "eng": 12.0, "pSize": 0.172}))
        self.assertTrue(self.viewer.canvas.q_axes_shown)
        self.viewer.show_q_check.setChecked(False)
        self.assertFalse(self.viewer.canvas.q_axes_shown)
        axes = self.viewer.canvas._axes
        self.assertEqual(axes.xaxis.get_ticks_position(), "bottom")
        self.assertEqual(axes.yaxis.get_ticks_position(), "left")
        self.viewer.show_q_check.setChecked(True)
        self.assertTrue(self.viewer.canvas.q_axes_shown)

    def test_q_axes_survive_a_new_image_size(self):
        import tifffile

        self.viewer.load_setup_file(self._setup_file("s.mat", {
            "BeamXY": np.array([150.0, 60.0]), "SDD": 2500.0, "eng": 12.0, "pSize": 0.172}))
        other = os.path.join(self.tmpdir, "bigger.tif")
        tifffile.imwrite(other, np.ones((250, 320), dtype=np.float32))
        self.viewer.open_path(other)
        self.app.processEvents()
        self.assertTrue(self.viewer.canvas.q_axes_shown)
        self.assertEqual(len(self.viewer.canvas._axes.child_axes), 2)


@unittest.skipUnless(HAVE_GUI, "PyQt6 / tifffile not installed")
class TestFontSize(unittest.TestCase):
    def test_default_font_is_10_points(self):
        from pysaxsproc.app import FONT_POINT_SIZE, MainWindow, apply_font_size
        from pysaxsproc.viewer.qtcompat import QtWidgets as W

        app = W.QApplication.instance() or W.QApplication([])
        original = app.font()
        try:
            apply_font_size(app)
            self.assertEqual(FONT_POINT_SIZE, 10)
            window = MainWindow()
            self.assertEqual(app.font().pointSize(), 10)
            self.assertEqual(window.batch.run_button.font().pointSize(), 10)
            window.close()
        finally:
            app.setFont(original)


if __name__ == "__main__":
    unittest.main()
