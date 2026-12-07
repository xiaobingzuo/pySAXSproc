"""Tests for Phase 2: the tilt model, peak finding, geometry fit, .mat reading.

The strongest tests here are the ones against MATLAB's own output
(``testdata/matlab_reference.npz``, extracted from a real saved session by
``tools/make_matlab_reference.py``): they pin the geometry convention and
coordinate origin to what the legacy toolkit actually computed, rather than
to what its source code appears to say.
"""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.calibration import (  # noqa: E402
    RingPeaks,
    TiltGeometry,
    find_ring_peaks,
    fit_geometry,
    fit_slice,
    q_at,
    q_to_two_theta,
    ring_radius,
    ring_trace,
)
from pysaxsproc.calibration.tilt import q_lookup_for  # noqa: E402
from pysaxsproc.io import apply_setup_to_geometry, read_setup_mat  # noqa: E402
from pysaxsproc.model import (  # noqa: E402
    CALIBRANT_STANDARDS,
    LoadedImage,
    ScatteringGeometry,
    Session,
)

TESTDATA = os.path.join(os.path.dirname(__file__), "..", "testdata")
REFERENCE = os.path.join(TESTDATA, "matlab_reference.npz")
MATLAB_EXAMPLE = os.path.join(
    os.path.dirname(__file__), "..", "..", "CMS_SAXS", "qCalDataExample.mat"
)


def synthetic_pattern(truth, shape, q_values, sigma_q, seed=0):
    """Rings of Gaussian profile in q on a flat background, with Poisson noise."""
    rows, columns = np.mgrid[1 : shape[0] + 1, 1 : shape[1] + 1]
    q = q_at(columns, rows, truth)
    expected = 50.0 + sum(
        1e3 * np.exp(-((q - ring) ** 2) / (2 * sigma_q**2)) for ring in q_values
    )
    return np.random.default_rng(seed).poisson(expected).astype(float)


class TestTiltModel(unittest.TestCase):
    def test_untilted_detector_reduces_to_textbook_formula(self):
        geometry = TiltGeometry.from_values(100, 200, 1000, 0.0, 12.0, 0.1)
        radius = 300.0
        expected = 4 * np.pi / geometry.wavelength_a * np.sin(
            0.5 * np.arctan(radius / geometry.sdd_px)
        )
        for dx, dy in ((radius, 0), (0, -radius), (radius / np.sqrt(2), radius / np.sqrt(2))):
            self.assertAlmostEqual(q_at(100 + dx, 200 + dy, geometry), expected, places=12)

    def test_q_is_zero_at_the_beam_centre(self):
        geometry = TiltGeometry.from_values(50.5, 60.5, 500, 15.0, 13.3, 0.172)
        self.assertEqual(q_at(50.5, 60.5, geometry), 0.0)

    def test_traced_ring_points_have_the_requested_q(self):
        for yaw in (0.0, 15.0, -10.0, 40.0):
            geometry = TiltGeometry.from_values(240, 900, 420, yaw, 13.3, 0.172)
            for q in (0.9, 1.6, 2.4):
                trace = ring_trace(q, geometry, n_points=720)
                points = trace.centre[np.all(np.isfinite(trace.centre), axis=1)]
                self.assertGreater(len(points), 100, (yaw, q))
                np.testing.assert_allclose(q_at(*points.T, geometry), q, atol=1e-10)

    def test_band_ends_bracket_the_ring_radially(self):
        geometry = TiltGeometry.from_values(500, 500, 2000, 5.0, 12.0, 0.1)
        trace = ring_trace(0.2, geometry, n_points=90, band_width=20)
        centre = np.array([500.0, 500.0])
        r_mid = np.hypot(*(trace.centre - centre).T)
        np.testing.assert_allclose(np.hypot(*(trace.inner - centre).T), r_mid - 10)
        np.testing.assert_allclose(np.hypot(*(trace.outer - centre).T), r_mid + 10)

    def test_no_intersection_gives_nan_not_a_wrong_point(self):
        # 60° tilt, 2θ = 40°: straight "up" the tilted detector the cone
        # never meets it.
        geometry = TiltGeometry.from_values(0, 0, 1000, 60.0, 12.0, 0.1)
        radius = ring_radius(np.array([np.pi / 2, -np.pi / 2]), np.deg2rad(40), geometry)
        self.assertTrue(np.isnan(radius[0]))
        self.assertTrue(np.isfinite(radius[1]) and radius[1] > 0)

    def test_unreachable_q_is_nan(self):
        wavelength = 1.0
        self.assertTrue(np.isnan(q_to_two_theta(4 * np.pi / wavelength + 0.1, wavelength)))

    def test_q_lookup_needs_a_beam_centre(self):
        geometry = ScatteringGeometry()
        self.assertIsNone(q_lookup_for(geometry))
        geometry.beam_x, geometry.beam_y = 10.0, 10.0
        lookup = q_lookup_for(geometry)
        # 0-based (9, 9) is the 1-based beam centre.
        self.assertEqual(lookup(9, 9), 0.0)
        self.assertGreater(lookup(100, 9), 0.0)


@unittest.skipUnless(os.path.exists(REFERENCE), "MATLAB reference fixture missing")
class TestAgainstMatlab(unittest.TestCase):
    """Pin the model to numbers MATLAB actually produced."""

    @classmethod
    def setUpClass(cls):
        cls.ref = np.load(REFERENCE)
        ref = cls.ref
        cls.geometry = TiltGeometry(
            beam_x=float(ref["beam_xy"][0]),
            beam_y=float(ref["beam_xy"][1]),
            sdd_px=float(ref["sdd_px"]),
            yaw_deg=float(ref["yaw_deg"]),
            wavelength_a=float(ref["wavelength_a"]),
        )

    def test_q_map_matches_calQCorrMaps_at_one_based_coordinates(self):
        ref = self.ref
        q = q_at(ref["qmap_col_1based"], ref["qmap_row_1based"], self.geometry)
        # 6e-7 is MATLAB's truncated pi (3.141592) in calQCorrMaps.c.
        np.testing.assert_allclose(q, ref["qmap_value"], atol=2e-6)

    def test_zero_based_coordinates_would_be_detectably_wrong(self):
        # Guards the test above: if 0- and 1-based agreed this closely, it
        # would not be pinning the origin at all.
        ref = self.ref
        q = q_at(ref["qmap_col_1based"] - 1, ref["qmap_row_1based"] - 1, self.geometry)
        self.assertGreater(np.max(np.abs(q - ref["qmap_value"])), 1e-3)

    def test_yaw_sign_convention(self):
        ref = self.ref
        q = q_at(ref["ring_x"], ref["ring_y"], self.geometry)
        flipped = self.geometry.replace(yaw_deg=-self.geometry.yaw_deg)
        q_flipped = q_at(ref["ring_x"], ref["ring_y"], flipped)
        self.assertLess(np.sqrt(np.mean((q - ref["ring_q"]) ** 2)), 0.002)
        self.assertGreater(np.sqrt(np.mean((q_flipped - ref["ring_q"]) ** 2)), 0.05)

    def test_fit_reproduces_the_stored_calibration(self):
        ref = self.ref
        rings = [
            RingPeaks(q=q, points=np.column_stack(
                (ref["ring_x"][ref["ring_q"] == q], ref["ring_y"][ref["ring_q"] == q])
            ))
            for q in np.unique(ref["ring_q"])
        ]
        pixel = float(ref["pixel_size_mm"])
        lb, ub = ref["bounds_lb"], ref["bounds_ub"]
        # Start away from the answer, inside MATLAB's own bounds.
        start = self.geometry.replace(
            beam_x=self.geometry.beam_x - 10,
            beam_y=self.geometry.beam_y + 20,
            sdd_px=self.geometry.sdd_px * 0.97,
            yaw_deg=16.0,
        )
        # fit_geometry bounds are symmetric about the start; choose half
        # widths that stay inside MATLAB's [lb, ub] box.
        half = {
            "beam_x": 40.0,
            "beam_y": 60.0,
            "sdd_px": 40.0 / pixel,
            "yaw_deg": 1.0,
        }
        result = fit_geometry(rings, start, half)
        fitted = result.geometry
        self.assertTrue(lb[0] <= fitted.beam_x <= ub[0])
        self.assertAlmostEqual(fitted.beam_x, self.geometry.beam_x, delta=1.0)
        self.assertAlmostEqual(fitted.beam_y, self.geometry.beam_y, delta=1.5)
        self.assertAlmostEqual(fitted.sdd_px / self.geometry.sdd_px, 1.0, delta=0.003)
        self.assertLess(result.cost, result.initial_cost)


class TestFitSlice(unittest.TestCase):
    def setUp(self):
        self.image = np.full((50, 60), 10.0)
        # A vertical ridge peaking at column x = 30.4 (1-based).
        columns = np.arange(1, 61)
        self.image += 500.0 * np.exp(-((columns - 30.4) ** 2) / (2 * 2.0**2))

    def test_finds_the_ridge(self):
        peak = fit_slice(self.image, (20, 25), (40, 25), band_width=21)
        self.assertIsNotNone(peak)
        self.assertAlmostEqual(peak[0], 30.4, delta=0.05)
        self.assertAlmostEqual(peak[1], 25.0)

    def test_masked_pixel_rejects_the_slice(self):
        mask = np.ones_like(self.image)
        mask[24, 33] = 0  # 1-based (34, 25), on the slice
        self.assertIsNone(fit_slice(self.image, (20, 25), (40, 25), 21, mask=mask))

    def test_slice_off_the_image_is_rejected(self):
        self.assertIsNone(fit_slice(self.image, (50, 25), (70, 25), 21))
        self.assertIsNone(fit_slice(self.image, (0, 25), (20, 25), 21))

    def test_last_column_is_usable(self):
        # MATLAB's strict "< imgSize" refused slices touching the edge; this
        # one ends exactly on column 40 of a 40-column image.
        image = np.full((10, 40), 10.0)
        image += 300 * np.exp(-((np.arange(1, 41) - 30) ** 2) / 8.0)
        self.assertIsNotNone(fit_slice(image, (20, 5), (40, 5), 21))

    def test_flat_slice_is_rejected(self):
        self.assertIsNone(fit_slice(np.full((50, 60), 7.0), (20, 25), (40, 25), 21))

    def test_tail_of_a_peak_outside_the_band_is_rejected(self):
        # The ridge is at 30.4; a band covering 33..53 only sees its tail.
        # MATLAB's acceptance test passed such slices with the centre parked
        # at the band edge, which drags the geometry fit off course.
        self.assertIsNone(fit_slice(self.image, (33, 25), (53, 25), 21))

    def test_narrow_band_falls_back_to_twenty(self):
        peak = fit_slice(self.image, (21, 25), (40, 25), band_width=2)
        self.assertIsNotNone(peak)
        self.assertAlmostEqual(peak[0], 30.4, delta=0.1)


class TestEndToEnd(unittest.TestCase):
    """Synthetic patterns with known geometry: perturb, refine, recover."""

    def test_saxs_untilted(self):
        truth = TiltGeometry.from_values(300.3, 280.7, 800.0, 0.0, 13.3, 0.172)
        q_values = CALIBRANT_STANDARDS["Agbeh_SAXS"].active_q()
        image = synthetic_pattern(truth, (600, 620), q_values, sigma_q=0.003)
        start = truth.replace(beam_x=304.0, beam_y=277.0, sdd_px=truth.sdd_px * 1.01)
        rings = find_ring_peaks(image, start, q_values, band_width=30)
        self.assertGreaterEqual(len(rings), 4)
        result = fit_geometry(
            rings, start, {"beam_x": 30, "beam_y": 30, "sdd_px": 300, "yaw_deg": 0}
        )
        fitted = result.geometry
        self.assertAlmostEqual(fitted.beam_x, truth.beam_x, delta=0.2)
        self.assertAlmostEqual(fitted.beam_y, truth.beam_y, delta=0.2)
        self.assertAlmostEqual(fitted.sdd_px / truth.sdd_px, 1.0, delta=5e-4)
        self.assertEqual(fitted.yaw_deg, 0.0)  # zero range = held fixed
        self.assertNotIn("yaw_deg", result.free)

    def test_tilted_waxs_converges_from_a_poor_start_in_two_passes(self):
        # The geometry of the MATLAB example: beam off the detector, 15° yaw.
        truth = TiltGeometry.from_values(242.9, 927.8, 420.5, 15.0, 13.3, 0.172)
        q_values = CALIBRANT_STANDARDS["Agbeh_WAXS"].active_q()
        image = synthetic_pattern(truth, (619, 487), q_values, sigma_q=0.005, seed=1)
        # Rings start 11-15 px off -- outside the ±10 px band.
        geometry = truth.replace(
            beam_x=truth.beam_x + 6, beam_y=truth.beam_y - 5,
            sdd_px=truth.sdd_px * 1.01, yaw_deg=15.5,
        )
        half = {"beam_x": 30, "beam_y": 30, "sdd_px": 50 / 0.172, "yaw_deg": 2}
        for _ in range(2):
            rings = find_ring_peaks(image, geometry, q_values, band_width=20)
            result = fit_geometry(rings, geometry, half)
            geometry = result.geometry
        self.assertAlmostEqual(geometry.beam_x, truth.beam_x, delta=0.3)
        self.assertAlmostEqual(geometry.beam_y, truth.beam_y, delta=0.3)
        self.assertAlmostEqual(geometry.sdd_px / truth.sdd_px, 1.0, delta=5e-4)
        self.assertAlmostEqual(geometry.yaw_deg, truth.yaw_deg, delta=0.05)

    def test_masked_region_yields_no_peaks_there(self):
        truth = TiltGeometry.from_values(300, 300, 800.0, 0.0, 13.3, 0.172)
        q_values = (0.10763,)
        image = synthetic_pattern(truth, (600, 600), q_values, sigma_q=0.003)
        mask = np.ones_like(image)
        mask[:, :300] = 0  # left half bad
        rings = find_ring_peaks(image, truth, q_values, band_width=30, mask=mask)
        self.assertTrue(np.all(rings[0].points[:, 0] > 300))


class TestFitGeometryEdgeCases(unittest.TestCase):
    def test_no_peaks_returns_the_start_unchanged(self):
        start = TiltGeometry.from_values(1, 2, 300, 0, 12, 0.1)
        result = fit_geometry([], start, {"beam_x": 10})
        self.assertIs(result.geometry, start)
        self.assertFalse(result.success)
        self.assertEqual(result.n_points, 0)

    def test_all_fixed_returns_the_start(self):
        start = TiltGeometry.from_values(1, 2, 300, 0, 12, 0.1)
        rings = [RingPeaks(q=0.1, points=np.array([[50.0, 2.0]]))]
        result = fit_geometry(rings, start, {})
        self.assertIs(result.geometry, start)
        self.assertEqual(result.message, "all parameters fixed")

    def test_parameter_stopped_at_its_limit_is_reported(self):
        truth = TiltGeometry.from_values(100, 100, 2000, 0.0, 12.0, 0.1)
        trace = ring_trace(0.1, truth, n_points=60)
        rings = [RingPeaks(q=0.1, points=trace.centre)]
        start = truth.replace(beam_x=90.0)  # truth is 10 px away ...
        result = fit_geometry(rings, start, {"beam_x": 3.0})  # ... allowed 3
        self.assertIn("beam_x", result.at_bound)
        self.assertAlmostEqual(result.geometry.beam_x, 93.0, places=3)


class TestSetupMatFile(unittest.TestCase):
    def _write(self, variables):
        from scipy.io import savemat

        handle = tempfile.NamedTemporaryFile(suffix=".mat", delete=False)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        savemat(handle.name, variables)
        return handle.name

    def test_waxs_setup_file(self):
        path = self._write({"waxs": {
            "BeamXY": np.array([242.948, 927.792]),
            "SDD": 420.477, "yaw": 15.0, "eng": 13.3, "pSize": 0.172,
            "isPilatus2m": 0, "calibrantName": "Agbeh_WAXS",
            "calibrantQValues": np.array([0.86104, 0.96867]),
        }})
        variable, fields = read_setup_mat(path)
        self.assertEqual(variable, "waxs")
        geometry = ScatteringGeometry()
        applied = apply_setup_to_geometry(fields, geometry)
        self.assertEqual((geometry.beam_x, geometry.beam_y), (242.948, 927.792))
        self.assertAlmostEqual(geometry.sdd_mm, 420.477)
        self.assertAlmostEqual(geometry.yaw_deg, 15.0)
        self.assertAlmostEqual(geometry.energy_kev, 13.3)
        self.assertEqual(geometry.detector, "Pilatus300K")
        self.assertEqual(geometry.calibrant_name, "Agbeh_WAXS")
        self.assertEqual(geometry.calibrant_q_values, (0.86104, 0.96867))
        self.assertIn("beam_x", applied)

    def test_qcaldata_dump_and_wavelength_fallback(self):
        path = self._write({"qCalData": {"scatt": {
            "BeamXY": np.array([10.0, 20.0]), "SDD": 2000.0,
            "wavelength": 12.398418746 / 12.0,
        }}})
        variable, fields = read_setup_mat(path)
        self.assertEqual(variable, "qCalData.scatt")
        geometry = ScatteringGeometry(energy_kev=8.0)
        apply_setup_to_geometry(fields, geometry)
        self.assertAlmostEqual(geometry.energy_kev, 12.0)

    def test_missing_fields_leave_geometry_alone(self):
        path = self._write({"saxs": {"SDD": 1234.0}})
        geometry = ScatteringGeometry(yaw_deg=3.0, beam_x=5.0)
        applied = apply_setup_to_geometry(read_setup_mat(path)[1], geometry)
        self.assertEqual(applied, ["sdd_mm"])
        self.assertEqual((geometry.yaw_deg, geometry.beam_x), (3.0, 5.0))

    def test_file_without_setup_struct_is_rejected(self):
        path = self._write({"something": np.arange(3)})
        with self.assertRaises(ValueError):
            read_setup_mat(path)

    @unittest.skipUnless(os.path.exists(MATLAB_EXAMPLE), "MATLAB source tree not present")
    def test_real_matlab_session_file(self):
        variable, fields = read_setup_mat(MATLAB_EXAMPLE)
        self.assertEqual(variable, "qCalData.scatt")
        geometry = ScatteringGeometry()
        apply_setup_to_geometry(fields, geometry)
        self.assertAlmostEqual(geometry.beam_x, 242.948)
        self.assertAlmostEqual(geometry.beam_y, 927.792)
        self.assertAlmostEqual(geometry.sdd_mm, 420.477)
        self.assertEqual(geometry.detector, "Pilatus300K")


class TestSessionKeepsCalibration(unittest.TestCase):
    def test_next_image_of_same_detector_keeps_fitted_geometry(self):
        session = Session()
        session.set_image(LoadedImage(data=np.zeros((619, 487))))
        self.assertEqual(session.geometry.detector, "Pilatus300K")
        session.geometry.beam_x, session.geometry.sdd_mm = 242.9, 420.5  # "fitted"
        session.set_image(LoadedImage(data=np.ones((619, 487))))
        self.assertEqual((session.geometry.beam_x, session.geometry.sdd_mm), (242.9, 420.5))

    def test_different_detector_still_loads_its_preset(self):
        session = Session()
        session.set_image(LoadedImage(data=np.zeros((619, 487))))
        session.set_image(LoadedImage(data=np.zeros((1679, 1475))))
        self.assertEqual(session.geometry.detector, "Pilatus2M")
        self.assertEqual(session.geometry.sdd_mm, 7500)


if __name__ == "__main__":
    unittest.main()
