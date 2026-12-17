"""Tests for the Qt-free parts of the viewer: intensity scaling, file listing.

The widget modules themselves cannot be imported here unless PyQt6 is
installed; :class:`TestQtModulesAreWellFormed` compiles them instead, which
catches syntax and indentation errors in an environment without Qt.
"""

import ast
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.io import list_image_files, list_subdirectories  # noqa: E402
from pysaxsproc.viewer.interaction import (  # noqa: E402
    DRAG_THRESHOLD_PX,
    is_drag,
    ordered_span,
    shift_limits,
    zoom_limits,
)
from pysaxsproc.viewer.scaling import (  # noqa: E402
    COLORMAPS,
    DEFAULT_LIMITS,
    DEFAULT_SCALING,
    LOG_FLOOR,
    SCALINGS,
    apply_scaling,
    auto_limits,
    format_pixel_readout,
)

SOURCE_ROOT = os.path.join(
    os.path.dirname(__file__), "..", "src", "pysaxsproc"
)


class TestScaling(unittest.TestCase):
    def test_linear_is_identity(self):
        image = np.array([[1.0, -2.0], [3.0, 0.0]])
        np.testing.assert_array_equal(apply_scaling(image, "linear"), image)

    def test_log_never_produces_nan_or_inf(self):
        # Zeros (unexposed / module gaps) and negatives (post offset
        # subtraction) are both normal in real detector data.
        image = np.array([[0.0, -5.0], [1.0, 1000.0]])
        scaled = apply_scaling(image, "log")
        self.assertTrue(np.all(np.isfinite(scaled)))
        self.assertAlmostEqual(scaled[0, 0], np.log10(LOG_FLOOR))
        self.assertAlmostEqual(scaled[1, 1], 3.0)

    def test_sqrt_clips_negatives_to_zero(self):
        scaled = apply_scaling(np.array([-4.0, 0.0, 9.0]), "sqrt")
        np.testing.assert_allclose(scaled, [0.0, 0.0, 3.0])

    def test_unknown_scaling_raises(self):
        with self.assertRaises(ValueError):
            apply_scaling(np.zeros((2, 2)), "bogus")

    def test_every_listed_scaling_works(self):
        image = np.array([[0.0, 1.0], [2.0, 3.0]])
        for scaling in SCALINGS:
            self.assertTrue(np.all(np.isfinite(apply_scaling(image, scaling))), scaling)

    def test_colormaps_are_unique(self):
        self.assertEqual(len(COLORMAPS), len(set(COLORMAPS)))


class TestDisplayDefaults(unittest.TestCase):
    """DEFAULT_LIMITS is expressed in the units of DEFAULT_SCALING.

    The two constants are only meaningful together: 0–5 is a decent range in
    log10(counts) and a useless one in raw counts, so changing the default
    scaling without revisiting the limits would open the viewer on a black
    image.  These tests exist to make that coupling fail loudly.
    """

    def test_default_scaling_is_offered(self):
        self.assertIn(DEFAULT_SCALING, SCALINGS)

    def test_default_limits_span_the_usual_saxs_decades(self):
        low, high = DEFAULT_LIMITS
        self.assertLess(low, high)
        # One count sits at the bottom of the range, 100 000 at the top.
        scaled = apply_scaling(np.array([1.0, 1e5]), DEFAULT_SCALING)
        self.assertAlmostEqual(float(scaled[0]), low)
        self.assertAlmostEqual(float(scaled[1]), high)

    def test_a_typical_pattern_is_not_clipped_away(self):
        """A pattern spanning 1–10^4 counts should land inside the range."""
        pattern = np.array([1.0, 50.0, 2000.0, 1e4])
        scaled = apply_scaling(pattern, DEFAULT_SCALING)
        low, high = DEFAULT_LIMITS
        self.assertTrue(((scaled >= low) & (scaled <= high)).all())


class TestAutoLimits(unittest.TestCase):
    def test_hot_pixel_does_not_dominate(self):
        image = np.full((100, 100), 10.0)
        image[0, 0] = 1e9  # a dead-hot pixel
        low, high = auto_limits(image, "linear")
        self.assertLess(high, 1e6)

    def test_zeros_excluded_from_range(self):
        # A detector that is 90% masked should still scale to the live pixels.
        image = np.zeros((10, 10))
        image[:1] = 50.0
        low, high = auto_limits(image, "linear")
        self.assertGreater(low, 0.0)

    def test_limits_are_ordered_and_finite(self):
        for image in (
            np.zeros((5, 5)),
            np.full((5, 5), 7.0),
            np.array([[np.nan, np.inf], [1.0, 2.0]]),
        ):
            for scaling in SCALINGS:
                low, high = auto_limits(image, scaling)
                self.assertTrue(np.isfinite(low) and np.isfinite(high))
                self.assertLess(low, high)

    def test_empty_image_gives_safe_default(self):
        self.assertEqual(auto_limits(np.array([])), (0.0, 1.0))


class TestPixelReadout(unittest.TestCase):
    def test_coordinates_are_one_based(self):
        # 1-based so what the user reads off screen can be typed straight
        # into the calibration panel / compared with a .mat beam centre.
        text = format_pixel_readout(0, 0, 42.0)
        self.assertIn("x = 1", text)
        self.assertIn("y = 1", text)
        self.assertIn("42", text)

    def test_missing_value_renders_dash(self):
        self.assertTrue(format_pixel_readout(5, 5, None).endswith("I = -"))

    def test_q_included_when_known(self):
        self.assertIn("q = 0.10763", format_pixel_readout(1, 1, 3.0, q=0.10763))


class TestFileListing(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def _touch(self, name):
        open(os.path.join(self.tmpdir.name, name), "w").close()

    def test_only_supported_extensions_listed(self):
        for name in ("a.tif", "b.h5", "notes.txt", "c.PNG", "d.mat"):
            self._touch(name)
        self.assertEqual(
            list_image_files(self.tmpdir.name), ["a.tif", "b.h5", "c.PNG"]
        )

    def test_scan_series_stays_in_order(self):
        for index in (10, 2, 1):
            self._touch(f"sample_{index:04d}.tif")
        self.assertEqual(
            list_image_files(self.tmpdir.name),
            ["sample_0001.tif", "sample_0002.tif", "sample_0010.tif"],
        )

    def test_directories_excluded(self):
        os.mkdir(os.path.join(self.tmpdir.name, "subdir.tif"))
        self._touch("real.tif")
        self.assertEqual(list_image_files(self.tmpdir.name), ["real.tif"])

    def test_missing_directory_returns_empty(self):
        self.assertEqual(list_image_files("/no/such/place"), [])

    def test_reverse_flips_the_order(self):
        for name in ("a.tif", "b.tif", "c.tif"):
            self._touch(name)
        self.assertEqual(
            list_image_files(self.tmpdir.name, reverse=True),
            ["c.tif", "b.tif", "a.tif"],
        )

    def test_sort_by_size(self):
        for name, size in (("big.tif", 300), ("small.tif", 10), ("mid.tif", 100)):
            with open(os.path.join(self.tmpdir.name, name), "wb") as handle:
                handle.write(b"\0" * size)
        self.assertEqual(
            list_image_files(self.tmpdir.name, sort_by="size"),
            ["small.tif", "mid.tif", "big.tif"],
        )

    def test_sort_by_time(self):
        # Set mtimes explicitly: writing three files takes far less than the
        # filesystem timestamp resolution, so real times would tie.
        for name, mtime in (("first.tif", 1000), ("third.tif", 3000), ("second.tif", 2000)):
            path = os.path.join(self.tmpdir.name, name)
            self._touch(name)
            os.utime(path, (mtime, mtime))
        self.assertEqual(
            list_image_files(self.tmpdir.name, sort_by="time"),
            ["first.tif", "second.tif", "third.tif"],
        )
        self.assertEqual(
            list_image_files(self.tmpdir.name, sort_by="time", reverse=True),
            ["third.tif", "second.tif", "first.tif"],
        )

    def test_equal_timestamps_break_ties_on_name(self):
        """A wobbling list is unusable when arrow-keying through a scan."""
        for name in ("b.tif", "a.tif", "c.tif"):
            path = os.path.join(self.tmpdir.name, name)
            self._touch(name)
            os.utime(path, (5000, 5000))
        self.assertEqual(
            list_image_files(self.tmpdir.name, sort_by="time"),
            ["a.tif", "b.tif", "c.tif"],
        )

    def test_unknown_sort_key_rejected(self):
        with self.assertRaises(ValueError):
            list_image_files(self.tmpdir.name, sort_by="colour")


class TestSubdirectoryListing(unittest.TestCase):
    """The folder panel's data source: detector folders, not files."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def test_only_directories_listed_sorted(self):
        for name in ("WAXS", "saxs", "PE"):
            os.mkdir(os.path.join(self.tmpdir.name, name))
        open(os.path.join(self.tmpdir.name, "a.tif"), "w").close()
        self.assertEqual(
            list_subdirectories(self.tmpdir.name), ["PE", "saxs", "WAXS"]
        )

    def test_missing_directory_returns_empty(self):
        self.assertEqual(list_subdirectories("/no/such/place"), [])


class TestColorbarReusePattern(unittest.TestCase):
    """Guards the matplotlib behaviour behind ``ImageCanvas._attach_colorbar``.

    ``canvas.py`` cannot be imported without Qt, so this mirrors its colourbar
    handling against matplotlib directly.  Creating a fresh colourbar on every
    image load looks harmless but steals a slice of the axes each time, so the
    image shrinks a few percent per load (0.724 -> 0.449 of the figure width
    over eight loads).  If someone "simplifies" ``_attach_colorbar`` back to a
    create-every-time version, this test is the warning.
    """

    def test_axes_width_is_stable_across_reloads(self):
        try:
            import matplotlib

            matplotlib.use("Agg")
            from matplotlib.figure import Figure
        except ImportError:  # pragma: no cover
            self.skipTest("matplotlib not installed")

        figure = Figure(figsize=(6, 6), layout="constrained")
        axes = figure.add_subplot(111)
        artist = None
        colorbar = None
        widths = []

        for size in range(100, 108):
            image = np.zeros((size, size))
            if artist is None or artist.get_array().shape != image.shape:
                axes.clear()
                artist = axes.imshow(image, origin="lower")
                if colorbar is None:
                    colorbar = figure.colorbar(
                        artist, ax=axes, fraction=0.046, pad=0.02
                    )
                else:
                    colorbar.update_normal(artist)
            else:
                artist.set_data(image)
            figure.canvas.draw()
            widths.append(axes.get_position().width)

        self.assertAlmostEqual(min(widths), max(widths), places=4)


class TestAxesClearDropsLimitCallbacks(unittest.TestCase):
    """Guards ``ImageCanvas._connect_view_callbacks``.

    The viewer's X/Y range fields are driven by matplotlib's ``xlim_changed``
    / ``ylim_changed`` callbacks.  ``Axes.clear()`` drops those callbacks
    while keeping the same registry object, so the subscription *looks*
    intact and silently stops firing -- the fields would track pan and zoom
    until the first image of a different shape, then quietly freeze.  Hence
    the reconnect after every clear.  If this test starts failing, matplotlib
    changed the behaviour and the reconnect may be removable.
    """

    def test_callbacks_do_not_survive_clear(self):
        try:
            import matplotlib

            matplotlib.use("Agg")
            from matplotlib.figure import Figure
        except ImportError:  # pragma: no cover
            self.skipTest("matplotlib not installed")

        figure = Figure()
        axes = figure.add_subplot(111)
        hits = []
        axes.callbacks.connect("xlim_changed", lambda _axes: hits.append("x"))

        axes.set_xlim(0, 10)
        self.assertEqual(hits, ["x"], "callback should fire before clear()")

        axes.clear()
        hits.clear()
        axes.set_xlim(0, 20)
        self.assertEqual(hits, [], "clear() is expected to drop the callback")

        # ...and reconnecting, which is what the canvas does, restores it.
        axes.callbacks.connect("xlim_changed", lambda _axes: hits.append("x"))
        axes.set_xlim(0, 30)
        self.assertEqual(hits, ["x"])


class TestMouseInteractionMaths(unittest.TestCase):
    """The arithmetic behind right-drag pan and left-drag rubber-band zoom."""

    def test_click_is_not_a_drag(self):
        self.assertFalse(is_drag(100.0, 100.0, 100.0, 100.0))
        # A hand that wobbles by a pixel or two is still picking a pixel.
        self.assertFalse(is_drag(100.0, 100.0, 102.0, 98.0))

    def test_movement_past_the_threshold_is_a_drag(self):
        far = 100.0 + DRAG_THRESHOLD_PX + 1.0
        self.assertTrue(is_drag(100.0, 100.0, far, 100.0))
        self.assertTrue(is_drag(100.0, 100.0, 100.0, far))

    def test_drag_is_checked_per_axis_not_by_distance(self):
        # A long horizontal drag with no vertical movement must register,
        # which is why the canvas tests each axis separately before zooming.
        self.assertTrue(is_drag(0.0, 50.0, 400.0, 50.0))

    def test_pan_slides_the_range_without_changing_its_width(self):
        low, high = shift_limits((10.0, 110.0), -25.0)
        self.assertAlmostEqual(low, -15.0)
        self.assertAlmostEqual(high, 85.0)
        self.assertAlmostEqual(high - low, 100.0)

    def test_zoom_keeps_the_cursor_pixel_fixed(self):
        centre = 40.0
        low, high = zoom_limits((0.0, 100.0), centre, 0.5)
        self.assertAlmostEqual(low, 20.0)
        self.assertAlmostEqual(high, 70.0)
        # The fraction of the range lying left of the cursor is unchanged,
        # which is what "anchored at the cursor" means.
        self.assertAlmostEqual((centre - low) / (high - low), 0.4)

    def test_zoom_out_is_the_inverse_of_zoom_in(self):
        limits = (0.0, 100.0)
        zoomed = zoom_limits(limits, 33.0, 0.8)
        restored = zoom_limits(zoomed, 33.0, 1.25)
        self.assertAlmostEqual(restored[0], limits[0])
        self.assertAlmostEqual(restored[1], limits[1])

    def test_span_is_ordered_so_drags_work_in_any_direction(self):
        self.assertEqual(ordered_span(5.0, 2.0), (2.0, 5.0))
        self.assertEqual(ordered_span(2.0, 5.0), (2.0, 5.0))


class TestZoomAndPanMaths(unittest.TestCase):
    FULL = (-0.5, 99.5, -0.5, 49.5)

    def test_zoom_in_about_the_middle_and_a_point(self):
        from pysaxsproc.viewer.interaction import zoom_view

        self.assertEqual(zoom_view((0, 100, 0, 50), 0.5), (25.0, 75.0, 12.5, 37.5))
        x0, x1, y0, y1 = zoom_view((0, 100, 0, 50), 0.5, centre=(80, 10))
        self.assertAlmostEqual((80 - x0) / (x1 - x0), 0.8)   # the point keeps its place
        self.assertAlmostEqual((10 - y0) / (y1 - y0), 0.2)

    def test_zoom_out_stops_at_the_full_image(self):
        from pysaxsproc.viewer.interaction import zoom_view

        view = (40, 60, 20, 30)
        for _ in range(20):
            view = zoom_view(view, 1.5, full=self.FULL)
        self.assertEqual(view, self.FULL)
        # zooming in is not limited
        self.assertLess(zoom_view(self.FULL, 0.5, full=self.FULL)[1] - zoom_view(self.FULL, 0.5, full=self.FULL)[0],
                        100)

    def test_pan_by_a_fraction_of_the_view(self):
        from pysaxsproc.viewer.interaction import pan_view

        self.assertEqual(pan_view((0, 100, 0, 50), 0.1, -0.2), (10.0, 110.0, -10.0, 40.0))


class TestQtModulesAreWellFormed(unittest.TestCase):
    """Parse the Qt-dependent modules so syntax errors fail fast here too."""

    QT_MODULES = (
        "app.py",
        os.path.join("calibration", "panel.py"),
        os.path.join("conversion", "mask_panel.py"),
        os.path.join("conversion", "panel.py"),
        os.path.join("oned", "panel.py"),
        os.path.join("oned", "subtract_panel.py"),
        os.path.join("batch", "panel.py"),
        os.path.join("viewer", "browser.py"),
        os.path.join("viewer", "canvas.py"),
        os.path.join("viewer", "panel.py"),
        os.path.join("viewer", "qtcompat.py"),
        os.path.join("viewer", "typed_spin.py"),
    )

    def test_modules_parse(self):
        for relative in self.QT_MODULES:
            path = os.path.join(SOURCE_ROOT, relative)
            with self.subTest(module=relative):
                self.assertTrue(os.path.exists(path), path)
                with open(path, encoding="utf-8") as handle:
                    ast.parse(handle.read(), filename=path)



class TestImageInfo(unittest.TestCase):
    """The Viewer's Image panel rows (pysaxsproc.viewer.info)."""

    def _rows(self, image, geometry):
        from pysaxsproc.viewer.info import image_info

        return dict(image_info(image, geometry))

    def test_hdf5_header_fields(self):
        from pysaxsproc.model import LoadedImage, ScatteringGeometry

        header = {
            "Sample_Time": b"2026-11-30 14:02:11", "ExposureTime": 0.5, "It_flux": 12345.6,
            "monoE": 13.3, "Beam_x_pixel": 1433.2, "Beam_y_pixel": 3059.0, "SDD": 2001.5,
            "UserName": "Some User", "ESAFNumber": np.array([b"271234"]),
        }
        image = LoadedImage(data=np.zeros((10, 12)), name="S1.h5", beamline="12-ID-B",
                            metadata=header)
        rows = self._rows(image, ScatteringGeometry())
        self.assertEqual(rows["Collection time"], "2026-11-30 14:02:11")
        self.assertEqual(rows["Exposure time"], "0.5 s")
        self.assertEqual(rows["Transmitted flux (It)"], "12345.6 (header)")
        self.assertEqual(rows["X-ray energy"], "13.3 keV (header)")
        self.assertEqual(rows["Beam centre (px)"], "(1433.20, 3059.00) header")
        self.assertEqual(rows["SDD"], "2001.50 mm header")
        self.assertEqual(rows["User name"], "Some User")
        self.assertEqual(rows["ESAF number"], "271234")

    def test_calibration_shown_beside_the_header(self):
        from pysaxsproc.model import LoadedImage, ScatteringGeometry

        image = LoadedImage(data=np.zeros((10, 12)), metadata={"Beam_x_pixel": 1.0,
                                                                "Beam_y_pixel": 2.0})
        geometry = ScatteringGeometry(beam_x=100.25, beam_y=200.5, sdd_mm=1500.0)
        rows = self._rows(image, geometry)
        self.assertEqual(rows["Beam centre (px)"],
                         "(100.25, 200.50) calibration<br>(1.00, 2.00) header")
        self.assertEqual(rows["SDD"], "1500.00 mm calibration")

    def test_tiff_with_meta_log_and_without(self):
        from pysaxsproc.model import LoadedImage, ScatteringGeometry

        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "SAXS"))
        os.makedirs(os.path.join(root, "Log"))
        path = os.path.join(root, "SAXS", "S00007.tif")
        open(path, "wb").close()
        image = LoadedImage(data=np.zeros((4, 4)), path=path, name="S00007.tif")
        bare = self._rows(image, ScatteringGeometry(energy_kev=13.3))
        self.assertIn("(file time)", bare["Collection time"])
        self.assertEqual(bare["Transmitted flux (It)"], "—")
        self.assertEqual(bare["X-ray energy"], "13.3 keV (setup)")
        self.assertEqual((bare["User name"], bare["ESAF number"]), ("—", "—"))
        with open(os.path.join(root, "Log", "L00007.meta"), "w") as handle:
            handle.write("% Date: Mon Dec 01 09:00:00 2026\n% Photodiode : 250\n"
                         "% X-ray Energy (keV) : 12.0\n% Exposure time (s) : 2.0\n")
        logged = self._rows(image, ScatteringGeometry())
        self.assertEqual(logged["Collection time"], "Mon Dec 01 09:00:00 2026 (log)")
        self.assertEqual(logged["Exposure time"], "2 s")
        self.assertEqual(logged["Transmitted flux (It)"], "250 (log)")
        self.assertEqual(logged["X-ray energy"], "12 keV (log)")


class TestQAxes(unittest.TestCase):
    """q_y / q_z axis maps (viewer.qaxes), against the tilt model and by hand."""

    def _geometry(self, **changes):
        from pysaxsproc.model.geometry import ScatteringGeometry

        geometry = ScatteringGeometry(beam_x=241.0, beam_y=101.0, sdd_mm=2000.0,
                                      yaw_deg=0.0, energy_kev=13.3, pixel_size_mm=0.172)
        for name, value in changes.items():
            setattr(geometry, name, value)
        return geometry

    def test_needs_a_beam_centre(self):
        from pysaxsproc.viewer.qaxes import QAxes

        self.assertIsNone(QAxes.from_geometry(self._geometry(beam_x=0.0)))
        self.assertIsNone(QAxes.from_geometry(self._geometry(sdd_mm=0.0)))
        self.assertIsNotNone(QAxes.from_geometry(self._geometry()))

    def test_zero_at_the_beam_and_agrees_with_the_q_readout(self):
        from pysaxsproc.calibration.tilt import TiltGeometry, two_theta_at
        from pysaxsproc.viewer.qaxes import QAxes

        for yaw in (0.0, 15.0):
            geometry = self._geometry(yaw_deg=yaw)
            axes = QAxes.from_geometry(geometry)
            tilt = TiltGeometry.from_scattering(geometry)
            # 0-based data coordinates; the beam centre is 1-based.
            self.assertAlmostEqual(float(axes.qy(240.0)), 0.0, places=12)
            self.assertAlmostEqual(float(axes.qz(100.0)), 0.0, places=12)
            # Along the beam row / column the transverse component is
            # k sin(2θ) (|q| = 2k sin θ also has a small part along the beam).
            for x in (0.0, 480.0):
                expected = axes.k * np.sin(two_theta_at(x + 1, 101.0, tilt))
                self.assertAlmostEqual(abs(float(axes.qy(x))), float(expected), places=10)
            for y in (0.0, 600.0):
                expected = axes.k * np.sin(two_theta_at(241.0, y + 1, tilt))
                self.assertAlmostEqual(abs(float(axes.qz(y))), float(expected), places=10)
            self.assertGreater(float(axes.qy(480.0)), 0)      # right is +q_y
            self.assertGreater(float(axes.qz(600.0)), 0)      # up is +q_z

    def test_inverse_round_trips(self):
        from pysaxsproc.viewer.qaxes import QAxes

        for yaw, ai in ((0.0, 0.0), (15.0, 0.0), (-10.0, 0.3), (0.0, 2.0)):
            axes = QAxes.from_geometry(self._geometry(yaw_deg=yaw, incident_angle_deg=ai))
            pixels = np.linspace(-500.0, 1500.0, 41)
            np.testing.assert_allclose(axes.x_of_qy(axes.qy(pixels)), pixels, atol=1e-6)
            np.testing.assert_allclose(axes.y_of_qz(axes.qz(pixels)), pixels, atol=1e-6)

    def test_alpha_i_puts_the_specular_spot_at_2k_sin_ai(self):
        from pysaxsproc.viewer.qaxes import QAxes

        ai = 0.2
        axes = QAxes.from_geometry(self._geometry(incident_angle_deg=ai))
        sdd_px = 2000.0 / 0.172
        specular_row = 100.0 + sdd_px * np.tan(np.deg2rad(2 * ai))   # 0-based
        self.assertAlmostEqual(float(axes.qz(100.0)), 0.0, places=12)          # direct beam
        self.assertAlmostEqual(float(axes.qz(specular_row)),
                               2 * axes.k * np.sin(np.deg2rad(ai)), places=10)
        # q_y does not depend on the incidence angle.
        flat = QAxes.from_geometry(self._geometry())
        self.assertAlmostEqual(float(axes.qy(400.0)), float(flat.qy(400.0)), places=12)


if __name__ == "__main__":
    unittest.main()
