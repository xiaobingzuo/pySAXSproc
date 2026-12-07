"""Tests for Phase 3: q bins, maps, averaging, masks, metadata, setup files.

Where the MATLAB side is C code (``calQRMap.c``, ``circularavgnew2c.c``), the
vectorised Python is checked against a *literal* loop-by-loop transcription
of that C, so the comparison is with MATLAB's algorithm rather than with a
second copy of this one.  Maps are also checked against MATLAB's own stored
output (``testdata/matlab_reference.npz``).
"""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.calibration import TiltGeometry, q_at  # noqa: E402
from pysaxsproc.conversion import (  # noqa: E402
    QArrayError,
    azimuthal_average,
    build_plan,
    convert_loaded,
    correction_map,
    find_metadata,
    load_setup,
    make_q_array,
    meta_file_for,
    output_path_for,
    parse_meta_file,
    pixel_bin_count,
    q_index_map,
    q_map,
    save_setup,
    scale_profile,
    sector_mask,
    write_dat,
)
from pysaxsproc.conversion import masks  # noqa: E402
from pysaxsproc.io import read_mask, read_setup_mat  # noqa: E402
from pysaxsproc.io.matfile import is_v73  # noqa: E402
from pysaxsproc.model import ConversionSettings, LoadedImage, ScatteringGeometry  # noqa: E402

TESTDATA = os.path.join(os.path.dirname(__file__), "..", "testdata")
REFERENCE = os.path.join(TESTDATA, "matlab_reference.npz")
MATLAB_EXAMPLE = os.path.join(
    os.path.dirname(__file__), "..", "..", "CMS_SAXS", "qCalDataExample.mat"
)


# --- literal transcriptions of the MATLAB C code -----------------------------

def calQRMap_literal(qmap, q_array):
    """calQRMap.c, loop for loop (0 outside the range, as in C)."""
    out = np.zeros(qmap.shape)
    for index, value in np.ndenumerate(qmap):
        for k in range(len(q_array) - 1):
            qk1, qk2 = q_array[k], q_array[k + 1]
            if (value - qk1) * (value - qk2) <= 0:
                out[index] = k if value - qk1 < 0.5 * (qk2 - qk1) else k + 1
                break
    return out


def circularavgnew2c_literal(img, mask, qcmap, qrmap, q_array, offset, limits):
    """circularavgnew2c.c, loop for loop; returns the 6-column matrix."""
    low, high = (limits[1], limits[0]) if limits[0] > limits[1] else limits
    n = len(q_array)
    avg, avg2, avg3, npx = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    for index, value in np.ndenumerate(img):
        if mask[index] > 0 and low < value < high:
            k = int(qrmap[index])
            v = value - offset
            avg[k] += v
            avg2[k] += v * v
            avg3[k] += qcmap[index]
            npx[k] += 1
    data = np.zeros((n, 6))
    for i in range(n):
        data[i, 0] = q_array[i]
        if npx[i] > 0:
            mean = avg[i] / npx[i]
            corr = avg3[i] / npx[i] * 1e-6
            data[i, 1] = mean * corr
            data[i, 2] = np.sqrt((avg2[i] / npx[i] - mean * mean) / npx[i]) * corr
            data[i, 3] = np.sqrt(avg[i]) / npx[i] * corr
            data[i, 5] = corr
        data[i, 4] = npx[i]
    return data


GEOMETRY = TiltGeometry.from_values(30.3, 25.6, 400.0, 4.0, 12.0, 0.172)


class TestQArray(unittest.TestCase):
    def test_linear_and_log(self):
        np.testing.assert_allclose(make_q_array("Linear", 0.1, 0.5, 5), [0.1, 0.2, 0.3, 0.4, 0.5])
        np.testing.assert_allclose(make_q_array("Log", 0.01, 1.0, 3), [0.01, 0.1, 1.0])
        np.testing.assert_allclose(make_q_array("LogQ", 0.01, 1.0, 3), [0.01, 0.1, 1.0])

    def test_comb_linear_three_segments(self):
        # MATLAB: [qMin:dq1:q2, q2+dq2:dq2:q3, q3+dq3:dq3:qMax]
        q = make_q_array("CombLinear", 0.01, 0.1, 0, comb=(0.01, 0.03, 0.02, 0.07, 0.03))
        np.testing.assert_allclose(q, [0.01, 0.02, 0.03, 0.05, 0.07, 0.10])

    def test_comb_linear_negative_q2_is_one_segment(self):
        q = make_q_array("CombLinear", 0.0, 0.05, 0, comb=(0.01, -1, 0, 0, 0))
        np.testing.assert_allclose(q, [0, 0.01, 0.02, 0.03, 0.04, 0.05])

    def test_comb_log_linear(self):
        q = make_q_array("CombLogLinear", 0.001, 0.5, 0, comb=(0.01, 3, 0.1, 0.3, 0.1))
        np.testing.assert_allclose(q[:3], [0.001, np.sqrt(0.001 * 0.01), 0.01])
        np.testing.assert_allclose(q[3:], [0.11, 0.21, 0.4, 0.5])

    def test_pixel_mode(self):
        bins = pixel_bin_count(1, 1, 4, 5)  # beam at a corner; far corner at 5 px
        self.assertEqual(bins, 6)
        q = make_q_array("Pixel", 0.0, 1.0, 0, pixel_bins=bins)
        self.assertEqual(len(q), 6)
        self.assertEqual(q[0], 0.0)

    def test_three_log_segments_count_exactly(self):
        q = make_q_array("3Log", 0.005, 0.7, 0, comb=(100, 0.1, 100, 0.5, 50))
        self.assertEqual(len(q), 250)                  # n1 + n2 + n3
        self.assertEqual(int(np.isclose(q, 0.1).sum()), 1)
        self.assertEqual(int(np.isclose(q, 0.5).sum()), 1)
        self.assertAlmostEqual(q[0], 0.005)
        self.assertAlmostEqual(q[-1], 0.7)
        self.assertTrue(np.all(np.diff(q) > 0))
        # Log-spaced within each segment: constant ratio.
        ratios = q[1:100] / q[:99]
        np.testing.assert_allclose(ratios, ratios[0])
        with self.assertRaises(QArrayError):
            make_q_array("3Log", 0.005, 0.4, 0, comb=(100, 0.1, 100, 0.5, 50))  # q3 > q max
        with self.assertRaises(QArrayError):
            make_q_array("3Log", 0.005, 0.7, 0, comb=(100.5, 0.1, 100, 0.5, 50))

    def test_no_mode_repeats_a_q_value(self):
        from pysaxsproc.conversion.qbins import COMB_DEFAULTS

        for mode, comb in COMB_DEFAULTS.items():
            q = make_q_array(mode, 0.005, 0.7, 0, comb)
            self.assertTrue(np.all(np.diff(q) > 0), mode)
        # A segment end landing exactly on q max is not repeated either.
        q = make_q_array("CombLinear", 0.01, 0.1, 0, comb=(0.01, 0.05, 0.05, -1, 0))
        np.testing.assert_allclose(q, [0.01, 0.02, 0.03, 0.04, 0.05, 0.1])

    def test_comb_linear_boundaries_past_q_max_end_the_array(self):
        q = make_q_array("CombLinear", 0.01, 0.3, 0, comb=(0.00025, 0.1, 0.0005, 0.35, 0.001))
        self.assertAlmostEqual(q[-1], 0.3)          # q3 = 0.35 > q max: two segments
        q = make_q_array("CombLinear", 0.01, 0.05, 0, comb=(0.01, 0.1, 0.0005, 0.35, 0.001))
        np.testing.assert_allclose(q, [0.01, 0.02, 0.03, 0.04, 0.05])

    def test_user_defaults(self):
        settings = ConversionSettings()
        settings.q_mode = "CombLinear"
        self.assertEqual(settings.comb, (0.00025, 0.1, 0.0005, 0.35, 0.001))
        settings.q_mode = "CombLogLinear"
        self.assertEqual(settings.comb, (0.1, 100, 0.002, 0.35, 0.005))
        settings.q_mode = "3Log"
        self.assertEqual(settings.comb, (100, 0.1, 100, 0.5, 50))

    def test_each_mode_keeps_its_own_parameters(self):
        settings = ConversionSettings(q_mode="CombLinear")
        settings.comb = (0.001, 0.2, 0.002, 0.3, 0.004)
        settings.q_mode = "3Log"
        self.assertEqual(settings.comb, (100, 0.1, 100, 0.5, 50))
        settings.q_mode = "CombLinear"
        self.assertEqual(settings.comb, (0.001, 0.2, 0.002, 0.3, 0.004))
        self.assertIsNot(ConversionSettings().combs, settings.combs)  # no shared default

    def test_bad_settings_explain_themselves(self):
        with self.assertRaises(QArrayError):
            make_q_array("Log", 0.0, 1.0, 10)
        with self.assertRaises(QArrayError):
            make_q_array("Linear", 0.5, 0.1, 10)
        with self.assertRaises(QArrayError):
            make_q_array("CombLinear", 0.1, 1.0, 0, comb=(0.01, 0.05, 0.01, 0.5, 0.1))


class TestMaps(unittest.TestCase):
    def test_index_map_matches_calQRMap_inside_the_range(self):
        qmap = q_map(GEOMETRY, (50, 60))
        q_array = np.linspace(qmap.min() + 0.01, qmap.max() - 0.01, 40)
        ours = q_index_map(qmap, q_array)
        literal = calQRMap_literal(qmap, q_array)
        inside = ours >= 0
        np.testing.assert_array_equal(ours[inside], literal[inside])

    def test_out_of_range_pixels_are_excluded_not_put_in_bin_zero(self):
        qmap = q_map(GEOMETRY, (50, 60))
        q_array = np.linspace(np.median(qmap), qmap.max(), 10)
        ours = q_index_map(qmap, q_array)
        self.assertTrue(np.all(ours[qmap < q_array[0]] == -1))
        # ... where MATLAB would have added them to the first bin:
        self.assertTrue(np.all(calQRMap_literal(qmap, q_array)[qmap < q_array[0]] == 0))

    def test_correction_map_at_zero_yaw_is_r_cubed_over_sdd(self):
        geometry = GEOMETRY.replace(yaw_deg=0.0)
        corr = correction_map(geometry, (10, 12))
        y, x = np.mgrid[1:11, 1:13]
        r = np.sqrt((x - geometry.beam_x) ** 2 + (y - geometry.beam_y) ** 2 + geometry.sdd_px ** 2)
        np.testing.assert_allclose(corr, r ** 3 / geometry.sdd_px)

    def test_sector_wedges(self):
        shape, beam = (201, 201), (101.0, 101.0)
        quarter = sector_mask(shape, *beam, 0, 90)
        self.assertAlmostEqual(quarter.mean(), 0.25, delta=0.01)
        through_zero = sector_mask(shape, *beam, 350, 10)
        # (Area fraction is not 20/360 on a square image -- the edge is
        # nearer than the corners -- so check the angles themselves.)
        y, x = np.mgrid[1:202, 1:202]
        azimuth = np.degrees(np.arctan2(y - beam[1], x - beam[0]))
        away = np.hypot(x - beam[0], y - beam[1]) > 2
        np.testing.assert_array_equal(through_zero[away], (np.abs(azimuth) <= 10)[away])
        self.assertTrue(through_zero[100, 200])      # straight right (0°)
        self.assertFalse(through_zero[200, 100])     # straight up (90°)
        # 90° is "up the screen": higher row index in the flipped image.
        up = sector_mask(shape, *beam, 80, 100)
        self.assertTrue(up[190, 100])
        self.assertFalse(up[10, 100])


@unittest.skipUnless(os.path.exists(REFERENCE), "MATLAB reference fixture missing")
class TestMapsAgainstMatlab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ref = np.load(REFERENCE)
        cls.ref = ref
        cls.geometry = TiltGeometry(
            beam_x=float(ref["beam_xy"][0]), beam_y=float(ref["beam_xy"][1]),
            sdd_px=float(ref["sdd_px"]), yaw_deg=float(ref["yaw_deg"]),
            wavelength_a=float(ref["wavelength_a"]),
        )
        cls.full = correction_map(cls.geometry, (619, 487))
        cls.qmap = q_map(cls.geometry, (619, 487))

    def _sample(self, array):
        return array[self.ref["qmap_row_1based"] - 1, self.ref["qmap_col_1based"] - 1]

    def test_correction_map_matches_qCMap(self):
        np.testing.assert_allclose(self._sample(self.full), self.ref["qcmap_value"], rtol=1e-7)

    def test_q_array_and_index_map_match(self):
        settings = ConversionSettings(q_mode=str(self.ref["q_mode"]), q_range_auto=False,
                                      q_min=float(self.ref["q_array"][0]),
                                      q_max=float(self.ref["q_array"][-1]),
                                      q_num=len(self.ref["q_array"]))
        plan = build_plan(self.geometry, settings, (619, 487))
        np.testing.assert_allclose(plan.q_array, self.ref["q_array"], atol=1e-12)
        ours = self._sample(plan.index_map)
        differ = ours != self.ref["qrmap_value"]
        # Only pixels sitting on a bin midpoint may differ (MATLAB's pi =
        # 3.141592 moves q by ~6e-7); none of the sampled ones do.
        self.assertLessEqual(differ.sum(), 1)


class TestAzimuthalAverage(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(3)
        self.shape = (40, 50)
        self.image = rng.poisson(200, self.shape).astype(float)
        self.image[5, 5] = 5e6        # above the high limit
        self.image[6, 6] = -3         # below the low limit
        self.mask = np.ones(self.shape)
        self.mask[10:15, :] = 0
        self.qmap = q_map(GEOMETRY, self.shape)
        self.corr = correction_map(GEOMETRY, self.shape)
        self.q_array = np.linspace(self.qmap.min(), self.qmap.max(), 30)
        self.index = q_index_map(self.qmap, self.q_array)

    def test_matches_circularavgnew2c_column_for_column(self):
        profile = azimuthal_average(self.image, self.mask, self.corr, self.index,
                                    self.q_array, offset=7.5, limits=(-1, 1e6))
        literal = circularavgnew2c_literal(self.image, self.mask, self.corr,
                                           calQRMap_literal(self.qmap, self.q_array),
                                           self.q_array, 7.5, (-1, 1e6))
        np.testing.assert_allclose(profile.as_matrix(), literal, rtol=1e-12, atol=1e-18)

    def test_limits_order_does_not_matter(self):
        a = azimuthal_average(self.image, None, self.corr, self.index, self.q_array,
                              limits=(-1, 1e6))
        b = azimuthal_average(self.image, None, self.corr, self.index, self.q_array,
                              limits=(1e6, -1))
        np.testing.assert_array_equal(a.intensity, b.intensity)

    def test_recovers_a_known_radial_profile(self):
        # An image that *is* a function of q averages back to that function.
        image = 1000.0 * np.exp(-self.qmap * 20.0)
        profile = azimuthal_average(image, None, np.full(self.shape, 1e6), self.index,
                                    self.q_array, limits=(-1, 1e9))
        filled = profile.filled
        expected = 1000.0 * np.exp(-self.q_array * 20.0)
        np.testing.assert_allclose(profile.intensity[filled], expected[filled], rtol=0.03)

    def test_scaling_matches_the_batch_path(self):
        profile = azimuthal_average(self.image, self.mask, self.corr, self.index, self.q_array)
        scaled = scale_profile(profile, abs_int_coeff=2.0, transmitted=4.0,
                               energy_kev=12.6, setup_energy_kev=12.0)
        filled = profile.filled
        np.testing.assert_allclose(scaled.intensity, profile.intensity[filled] * 2 / 4 * 1e-6)
        np.testing.assert_allclose(scaled.q, profile.q[filled] * 12.6 / 12.0)
        unnormalised = scale_profile(profile, transmitted=-1)
        self.assertEqual(unnormalised.factor, 1e-6)


class TestErrorModels(unittest.TestCase):
    def setUp(self):
        self.shape = (60, 70)
        self.qmap = q_map(GEOMETRY, self.shape)
        self.corr = correction_map(GEOMETRY, self.shape)
        self.q_array = np.linspace(self.qmap.min(), self.qmap.max(), 12)
        self.index = q_index_map(self.qmap, self.q_array)

    def test_sem_is_the_default_and_matches_column_3(self):
        image = np.random.default_rng(0).poisson(100, self.shape).astype(float)
        profile = azimuthal_average(image, None, self.corr, self.index, self.q_array)
        default = scale_profile(profile)
        np.testing.assert_allclose(default.std_error, profile.std_error[profile.filled] * 1e-6)
        self.assertEqual(ConversionSettings().error_model, "SEM")

    def test_poisson_uses_raw_counts_even_with_an_offset(self):
        from pysaxsproc.conversion.integrate import intensity_error

        image = np.full(self.shape, 110.0)
        profile = azimuthal_average(image, None, self.corr, self.index, self.q_array,
                                    offset=10.0)
        error = intensity_error(profile, "Poisson")
        filled = profile.filled
        expected = np.sqrt(110.0 * profile.pixels[filled]) / profile.pixels[filled] \
            * profile.correction[filled]
        np.testing.assert_allclose(error[filled], expected)
        # The C code's column 4 is left as it was (raw - offset), for comparison.
        self.assertTrue(np.all(profile.poisson_error[filled] < error[filled]))
        with self.assertRaises(ValueError):
            intensity_error(profile, "bogus")

    def test_poisson_matches_the_true_scatter_with_an_offset(self):
        from pysaxsproc.conversion.integrate import intensity_error

        # A photon-counting detector: every recorded count is a photon, and
        # the offset is a constant subtracted afterwards (e.g. a background
        # estimate).  The noise is that of all 90 counts per pixel.
        # (A noiseless electronic pedestal would be a different detector --
        # an integrating one, where the Poisson model does not apply at all.)
        rng = np.random.default_rng(4)
        offset = 40.0
        runs = [azimuthal_average(rng.poisson(90.0, self.shape).astype(float), None, self.corr,
                                  self.index, self.q_array, offset=offset)
                for _ in range(400)]
        true = np.array([p.intensity for p in runs]).std(axis=0, ddof=1)
        reported = np.mean([intensity_error(p, "Poisson") for p in runs], axis=0)
        filled = runs[0].pixels > 20
        np.testing.assert_allclose(reported[filled] / true[filled], 1.0, atol=0.2)

    def test_gain_model_with_unit_gain_is_the_c_column_4(self):
        from pysaxsproc.conversion.integrate import intensity_error

        image = np.random.default_rng(1).poisson(200, self.shape).astype(float)
        profile = azimuthal_average(image, None, self.corr, self.index, self.q_array, offset=20.0)
        np.testing.assert_allclose(intensity_error(profile, "Poisson + gain", 1.0, 0.0),
                                   profile.poisson_error)

    def test_gain_model_matches_an_integrating_detector(self):
        """Simulated CCD/flat panel: gain 8 ADU/photon, read noise 12 ADU, dark 100.

        Gain-corrected Poisson must match the true scatter; plain Poisson
        (which takes ADU for photons) is off by about sqrt(gain).
        """
        from pysaxsproc.conversion.integrate import intensity_error

        rng = np.random.default_rng(7)
        gain, read_noise, dark = 8.0, 12.0, 100.0
        photons = 30.0 * (1 + 2 * (self.qmap - self.qmap.min()) / np.ptp(self.qmap))
        runs = []
        for _ in range(400):
            adu = gain * rng.poisson(photons) + dark + rng.normal(0, read_noise, self.shape)
            runs.append(azimuthal_average(adu, None, self.corr, self.index, self.q_array,
                                          offset=dark, limits=(-1e9, 1e12)))
        true = np.array([p.intensity for p in runs]).std(axis=0, ddof=1)
        filled = runs[0].pixels > 30

        def ratio(model, *args):
            reported = np.mean([intensity_error(p, model, *args) for p in runs], axis=0)
            return reported[filled] / true[filled]

        np.testing.assert_allclose(ratio("Poisson + gain", gain, read_noise), 1.0, atol=0.15)
        self.assertTrue(np.all(ratio("Poisson") < 0.6))          # ~1/sqrt(8) too small

    def test_dat_header_names_the_model(self):
        folder = tempfile.mkdtemp()
        geometry = ScatteringGeometry(beam_x=30.3, beam_y=25.6, sdd_mm=400.0,
                                      pixel_size_mm=0.172)
        for model in ("SEM", "Poisson"):
            settings = ConversionSettings(q_num=10, error_model=model)
            plan = build_plan(TiltGeometry.from_scattering(geometry), settings, self.shape)
            image = LoadedImage(data=np.full(self.shape, 100.0), path=os.path.join(folder, "S1.tif"))
            result = convert_loaded(image, None, plan, settings, 12.0)[0]
            path = os.path.join(folder, f"{model}.dat")
            write_dat(path, result, geometry, settings)
            with open(path) as handle:
                self.assertIn(f"# I(q) error model: {model} (", handle.read())


class TestMeasureGainTool(unittest.TestCase):
    def test_recovers_gain_and_read_noise_despite_fixed_patterns(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
        from measure_gain import measure

        rng = np.random.default_rng(3)
        shape, gain, read_noise = (300, 400), 8.0, 12.0
        pattern = 100 + 20 * rng.random(shape)                  # fixed dark pattern
        sensitivity = 1 + 0.1 * rng.standard_normal(shape)      # flat-field variation
        beam = np.outer(np.linspace(0.7, 1.3, shape[0]), np.ones(shape[1]))

        def frame(photons):
            return (gain * rng.poisson(photons * sensitivity * beam) + pattern
                    + rng.normal(0, read_noise, shape))

        darks = (frame(0), frame(0))
        pairs = [(frame(level), frame(level)) for level in (50, 400, 2000)]
        measured_gain, measured_noise, rows = measure(darks, pairs)
        self.assertAlmostEqual(measured_gain, gain, delta=0.3)
        self.assertAlmostEqual(measured_noise, read_noise, delta=0.3)
        one_pair, _, _ = measure(darks, pairs[1:2], region=(10, 300, 20, 200))
        self.assertAlmostEqual(one_pair, gain, delta=0.5)


class TestMasks(unittest.TestCase):
    def test_shapes(self):
        shape = (20, 30)
        square = masks.polygon_selection(shape, [(4.5, 4.5), (9.5, 4.5), (9.5, 9.5), (4.5, 9.5)])
        self.assertEqual(square.sum(), 25)
        self.assertTrue(square[5, 5] and not square[5, 10])
        self.assertEqual(masks.rectangle_selection(shape, 5, 5, 9, 9).sum(), 25)
        circle = masks.circle_selection(shape, 15, 10, 3)
        self.assertTrue(circle[10, 15] and circle[10, 18] and not circle[10, 19])

    def test_polygon_partly_off_the_image(self):
        selection = masks.polygon_selection((10, 10), [(-5, -5), (4, -5), (4, 4), (-5, 4)])
        self.assertEqual(selection.sum(), 25)

    def test_threshold_and_apply(self):
        image = np.array([[0.0, 5.0], [np.nan, 2e6]])
        selection = masks.threshold_selection(image, below=1, above=1e6)
        np.testing.assert_array_equal(selection, [[True, False], [True, True]])
        mask = masks.apply_selection(masks.empty_mask((2, 2)), selection, masked=True)
        np.testing.assert_array_equal(mask, [[0, 1], [0, 0]])
        mask = masks.apply_selection(mask, np.array([[True, False], [False, False]]), masked=False)
        np.testing.assert_array_equal(mask, [[1, 1], [0, 0]])

    def test_combine_is_and(self):
        a = np.array([[1.0, 0.0], [1.0, 1.0]])
        b = np.array([[1.0, 1.0], [0.0, 1.0]])
        np.testing.assert_array_equal(masks.combine(a, b), [[1, 0], [0, 1]])

    def test_write_then_read_keeps_orientation(self):
        mask = np.ones((6, 4))
        mask[0, 0] = 0  # row 0 = bottom of the displayed image
        path = os.path.join(tempfile.mkdtemp(), "m.bmp")
        masks.write_mask(path, mask)
        np.testing.assert_array_equal(read_mask(path), mask)


class TestMetadata(unittest.TestCase):
    META = (
        "% Date: Tue Mar 01 10:00:00 2022\n"
        "% Data Directory : /data/run1\n"
        "% I0 : 12345\n"
        "% Photodiode : 400\n"
        "% X-ray Energy (keV) : 13.3\n"
        "% Exposure time (s) : 2.0\n"
        "% Set exposure time (s) : 1.0\n"
    )

    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "SAXS"))
        os.makedirs(os.path.join(self.root, "Log"))
        self.image = os.path.join(self.root, "SAXS", "S00042.tif")

    def test_meta_file_location(self):
        self.assertEqual(meta_file_for(self.image),
                         os.path.join(os.path.abspath(self.root), "Log", "L00042.meta"))

    def test_parse_with_exposure_rescale(self):
        path = meta_file_for(self.image)
        with open(path, "w") as handle:
            handle.write(self.META)
        info = parse_meta_file(path)
        # Ran 2 s instead of 1 s: intensities scaled by 1/2.
        self.assertAlmostEqual(info.transmitted, 200.0)
        self.assertAlmostEqual(info.incident, 6172.5)
        self.assertAlmostEqual(info.energy_kev, 13.3)
        self.assertEqual(info.date, "Tue Mar 01 10:00:00 2022")
        self.assertEqual(find_metadata(self.image, {"It_flux": 9}).source, "meta file")

    def test_hdf5_header_fallback_and_nothing(self):
        info = find_metadata(self.image, {"It_flux": 9.0, "monoE": 12.0})
        self.assertEqual((info.transmitted, info.energy_kev, info.source), (9.0, 12.0, "HDF5 header"))
        self.assertIsNone(find_metadata(self.image, {}).transmitted)


class TestSetupFiles(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.geometry = ScatteringGeometry(
            energy_kev=12.0, beam_x=30.3, beam_y=25.6, sdd_mm=400.0, yaw_deg=4.0,
            pixel_size_mm=0.172, rows=50, columns=60, detector="Pilatus300K",
            calibrant_name="Agbeh_WAXS", calibrant_q_values=(0.86104, 0.96867),
        )
        self.settings = ConversionSettings(q_mode="Log", q_range_auto=False,
                                           q_min=0.01, q_max=0.3, q_num=40,
                                           offset=2.5, limits=(-1.0, 5e5),
                                           abs_int_coeff=3.5, abs_int_standard="Water",
                                           sector_on=True, sector_start=10, sector_end=80)
        self.mask = np.ones((50, 60))
        self.mask[:5, :7] = 0
        self.plan = build_plan(TiltGeometry.from_scattering(self.geometry), self.settings, (50, 60))

    def test_round_trip(self):
        path = os.path.join(self.folder, "waxssetup.mat")
        written = save_setup(path, self.geometry, self.settings, self.mask, self.plan)
        self.assertTrue(all(os.path.exists(p) for p in written))
        self.assertTrue(os.path.exists(os.path.join(self.folder, "SetupFiles", "waxssetup_mask.bmp")))

        variable, fields = read_setup_mat(path)
        self.assertEqual(variable, "waxs")             # Pilatus300K -> waxs
        self.assertEqual(fields["qMode"], "LogQ")      # what MATLAB's loader expects
        self.assertEqual(fields["qRMap"].min(), 0)     # never -1 for the C code
        self.assertEqual(fields["mask"].dtype, np.uint8)

        geometry = ScatteringGeometry()
        loaded = load_setup(path, geometry)
        self.assertAlmostEqual(geometry.beam_x, 30.3)
        self.assertEqual(geometry.detector, "Pilatus300K")
        self.assertEqual(loaded.shape, (50, 60))
        self.assertLess(loaded.q_map_mismatch, 1e-12)
        s = loaded.settings
        self.assertEqual((s.q_mode, s.q_num, s.offset, s.limits, s.abs_int_coeff),
                         ("Log", 40, 2.5, (-1.0, 5e5), 3.5))
        self.assertEqual((s.sector_on, s.sector_start, s.sector_end), (True, 10.0, 80.0))
        np.testing.assert_array_equal(loaded.mask, self.mask)
        self.assertEqual(read_mask(written[2]).shape, (50, 60))

    def test_error_model_round_trip(self):
        settings = ConversionSettings(error_model="Poisson")
        path = os.path.join(self.folder, "saxssetup.mat")
        save_setup(path, self.geometry, settings, None, self.plan)
        self.assertEqual(read_setup_mat(path)[1]["errorModel"], "Poisson")
        self.assertEqual(load_setup(path, ScatteringGeometry()).settings.error_model, "Poisson")
        # A MATLAB file has no such field: SEM, the MATLAB behaviour.
        if os.path.exists(MATLAB_EXAMPLE):
            self.assertEqual(load_setup(MATLAB_EXAMPLE, ScatteringGeometry()).settings.error_model,
                             "SEM")

    def test_gain_and_read_noise_round_trip(self):
        settings = ConversionSettings(error_model="Poisson + gain", detector_gain=6.5,
                                      read_noise=9.25)
        path = os.path.join(self.folder, "laxssetup.mat")
        save_setup(path, self.geometry, settings, None, self.plan)
        loaded = load_setup(path, ScatteringGeometry()).settings
        self.assertEqual((loaded.error_model, loaded.detector_gain, loaded.read_noise),
                         ("Poisson + gain", 6.5, 9.25))

    def test_three_log_round_trip(self):
        settings = ConversionSettings(q_mode="3Log", q_range_auto=False,
                                      q_min=0.01, q_max=0.3)
        settings.comb = (20, 0.05, 30, 0.2, 10)
        plan = build_plan(TiltGeometry.from_scattering(self.geometry), settings, (50, 60))
        self.assertEqual(len(plan.q_array), 60)
        path = os.path.join(self.folder, "saxssetup.mat")
        save_setup(path, self.geometry, settings, None, plan)
        _, fields = read_setup_mat(path)
        self.assertEqual((fields["qMode"], fields["qChoice"]), ("3Log", 6))
        loaded = load_setup(path, ScatteringGeometry())
        self.assertEqual(loaded.settings.q_mode, "3Log")
        self.assertEqual(loaded.settings.comb, (20, 0.05, 30, 0.2, 10))

    def test_v73_file_written_the_way_matlab_does(self):
        """A hand-built MATLAB v7.3 file: HDF5, 512-byte header, column-major.

        Not a real MATLAB file -- none was available -- but laid out per
        MATLAB's v7.3 conventions: struct = group, arrays transposed, char =
        uint16 with MATLAB_class, empty arrays flagged MATLAB_empty.
        """
        import h5py

        path = os.path.join(self.folder, "v73.mat")
        mask = np.ones((50, 60), dtype=np.uint8)
        mask[0, :] = 0
        with h5py.File(path, "w", userblock_size=512) as handle:
            group = handle.create_group("saxs")
            group.attrs["MATLAB_class"] = np.bytes_("struct")

            def put(name, value, matlab_class="double"):
                data = np.atleast_2d(value)
                ds = group.create_dataset(name, data=data.T)
                ds.attrs["MATLAB_class"] = np.bytes_(matlab_class)

            put("BeamXY", np.array([[30.3, 25.6]]))
            put("SDD", 400.0)
            put("yaw", 4.0)
            put("eng", 12.0)
            put("pSize", 0.172)
            put("row", 50.0)
            put("col", 60.0)
            put("isPilatus2m", 1.0)
            put("mask", mask, "uint8")
            put("qMap", q_map(TiltGeometry.from_scattering(self.geometry), (50, 60)))
            text = group.create_dataset("qMode", data=np.array([[ord(c)] for c in "Linear"],
                                                               dtype=np.uint16))
            text.attrs["MATLAB_class"] = np.bytes_("char")
            empty = group.create_dataset("sectorMask", data=np.array([0, 0], dtype=np.uint64))
            empty.attrs["MATLAB_class"] = np.bytes_("double")
            empty.attrs["MATLAB_empty"] = np.uint8(1)
        with open(path, "r+b") as handle:  # MATLAB's text header
            handle.write(b"MATLAB 7.3 MAT-file".ljust(116, b" "))

        self.assertTrue(is_v73(path))
        geometry = ScatteringGeometry()
        loaded = load_setup(path, geometry)
        self.assertEqual(loaded.variable, "saxs")
        self.assertEqual((geometry.beam_x, geometry.beam_y), (30.3, 25.6))
        self.assertEqual(geometry.detector, "Pilatus2M")
        self.assertEqual(loaded.settings.q_mode, "Linear")
        np.testing.assert_array_equal(loaded.mask[0], 0)   # orientation survived
        self.assertLess(loaded.q_map_mismatch, 1e-12)      # transposition right

    @unittest.skipUnless(os.path.exists(MATLAB_EXAMPLE), "MATLAB source tree not present")
    def test_real_matlab_session(self):
        geometry = ScatteringGeometry()
        loaded = load_setup(MATLAB_EXAMPLE, geometry)
        self.assertLess(loaded.q_map_mismatch, 1e-5)
        self.assertFalse(loaded.settings.sector_on)    # absent fields must not read as True
        self.assertEqual(loaded.settings.abs_int_coeff, 1.0)
        self.assertEqual((loaded.settings.q_min, loaded.settings.q_max), (0.84, 2.67))
        self.assertEqual(loaded.mask.shape, (619, 487))


class TestMapPanels(unittest.TestCase):
    def setUp(self):
        self.geometry = TiltGeometry.from_values(30.3, 25.6, 400.0, 0.0, 12.0, 0.172)
        settings = ConversionSettings(q_range_auto=False, q_min=0.02, q_max=0.2, q_num=20,
                                      sector_on=True, sector_start=0, sector_end=90)
        self.plan = build_plan(self.geometry, settings, (50, 60))
        self.mask = np.ones((50, 60))
        self.mask[:5] = 0

    def test_current_panels(self):
        from pysaxsproc.conversion.maps_view import panels_for_plan

        panels = panels_for_plan(self.plan, self.mask, np.ones((50, 60)))
        titles = [p.title for p in panels]
        self.assertEqual(len(panels), 6)
        self.assertTrue(titles[0].startswith("q map") and titles[3].startswith("Mask"))
        index = panels[2].data
        self.assertTrue(np.isnan(index[self.plan.index_map < 0]).all())  # blank, not bin 0
        self.assertIn("300 masked", panels[3].stats)
        used = panels[4].data
        expected = (self.plan.index_map >= 0) & (self.mask > 0) & self.plan.sector
        np.testing.assert_array_equal(used, expected.astype(float))
        overlay = panels[5].data
        np.testing.assert_array_equal(overlay[0, 0], (1.0, 0.0, 1.0, 1.0))  # masked = magenta

    def test_without_mask_or_image(self):
        from pysaxsproc.conversion.maps_view import panels_for_plan

        panels = panels_for_plan(self.plan, None)
        self.assertEqual(len(panels), 5)
        self.assertIn("no mask", panels[3].stats)

    def test_stored_panels_from_a_saved_setup(self):
        from pysaxsproc.conversion.maps_view import panels_for_setup_fields

        geometry = ScatteringGeometry(beam_x=30.3, beam_y=25.6, sdd_mm=400.0,
                                      pixel_size_mm=0.172, detector="Pilatus300K")
        path = os.path.join(tempfile.mkdtemp(), "s.mat")
        save_setup(path, geometry, ConversionSettings(), self.mask, self.plan)
        _, fields = read_setup_mat(path)
        panels = panels_for_setup_fields(fields, np.ones((50, 60)))
        self.assertEqual([p.title.split(" (")[0] for p in panels],
                         ["Stored q map", "Stored correction map", "Stored q-index map",
                          "Stored mask", "Stored mask on current image"])
        wrong = panels_for_setup_fields(fields, np.ones((10, 10)))
        self.assertIn("cannot overlay", wrong[-1].stats)


class TestSortByTime(unittest.TestCase):
    def test_oldest_first_ties_by_name_missing_last(self):
        from pysaxsproc.conversion.run import sort_by_time

        folder = tempfile.mkdtemp()
        paths = {}
        for name, stamp in (("c.tif", 100), ("a.tif", 300), ("B.tif", 200), ("d.tif", 200)):
            paths[name] = os.path.join(folder, name)
            open(paths[name], "w").close()
            os.utime(paths[name], (stamp, stamp))
        missing = os.path.join(folder, "gone.tif")
        ordered = sort_by_time([paths["a.tif"], missing, paths["d.tif"],
                                paths["c.tif"], paths["B.tif"]])
        self.assertEqual([os.path.basename(p) for p in ordered],
                         ["c.tif", "B.tif", "d.tif", "a.tif", "gone.tif"])


class TestParallelWorkers(unittest.TestCase):
    def test_workers_give_identical_results(self):
        import tifffile

        from pysaxsproc.conversion import convert_file
        from pysaxsproc.conversion.run import convert_in_worker, start_workers

        folder = tempfile.mkdtemp()
        shape = (60, 70)
        rng = np.random.default_rng(5)
        paths = []
        for i in range(4):
            path = os.path.join(folder, f"S{i:05d}.tif")
            tifffile.imwrite(path, rng.poisson(50 + 10 * i, shape).astype(np.int32))
            paths.append(path)
        geometry = ScatteringGeometry(beam_x=30.3, beam_y=25.6, sdd_mm=400.0,
                                      pixel_size_mm=0.172, detector="Other")
        settings = ConversionSettings(q_num=30, sector_on=True, sector_start=0, sector_end=180)
        mask = np.ones(shape)
        mask[:10] = 0
        plan = build_plan(TiltGeometry.from_scattering(geometry), settings, shape)
        with start_workers(2, geometry, plan, settings, mask) as pool:
            parallel = [pool.submit(convert_in_worker, p).result() for p in paths]
        for path, (results, seconds) in zip(paths, parallel):
            reference = convert_file(path, mask, plan, settings, geometry, write=False)[0]
            np.testing.assert_array_equal(results[0].scaled.intensity, reference.scaled.intensity)
            np.testing.assert_array_equal(results[0].profile.pixels, reference.profile.pixels)
            self.assertTrue(os.path.exists(results[0].output_path))
            self.assertGreater(seconds, 0)


class TestConvertAndWrite(unittest.TestCase):
    def test_stack_frames_and_dat_file(self):
        folder = tempfile.mkdtemp()
        os.makedirs(os.path.join(folder, "SAXS"))
        source = os.path.join(folder, "SAXS", "S00001.h5")
        geometry = ScatteringGeometry(energy_kev=12.0, beam_x=30.3, beam_y=25.6,
                                      sdd_mm=400.0, pixel_size_mm=0.172, detector="Other")
        settings = ConversionSettings(q_num=20)
        shape = (50, 60)
        plan = build_plan(TiltGeometry.from_scattering(geometry), settings, shape)
        stack = np.stack([np.full(shape, 100.0), np.full(shape, 300.0)])
        image = LoadedImage(data=stack, path=source, name="S00001.h5",
                            metadata={"It_flux": 2.0, "monoE": 12.0})
        results = convert_loaded(image, None, plan, settings, geometry.energy_kev)
        self.assertEqual(len(results), 2)
        self.assertTrue(results[0].normalized)
        ratio = results[1].scaled.intensity / results[0].scaled.intensity
        np.testing.assert_allclose(ratio, 3.0)

        out = output_path_for(source, settings, 1, 2)
        self.assertEqual(out, os.path.join(os.path.abspath(folder), "SAXS", "Averaged",
                                           "S00001_f0002.dat"))
        write_dat(out, results[1], geometry, settings)
        with open(out) as handle:
            text = handle.read()
        self.assertIn("# Frame:  2 of 2", text)
        self.assertIn("# Photodiode Value (It):  2.0000", text)
        self.assertIn("normallized by transmitted flux", text)
        data = np.loadtxt(out, comments="#")
        self.assertEqual(data.shape[1], 3)
        np.testing.assert_allclose(data[:, 1], results[1].scaled.intensity, rtol=1e-6)


from pysaxsproc.conversion.absint import (  # noqa: E402
    IO_WATER,
    REFERENCE_GLASSY_CARBON,
    Curve,
    glassy_carbon_coefficient,
    read_curve,
    water_coefficient,
)

WATER_EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "CMS_SAXS",
                             "GlassyCarbon", "Swat3_00192_avg_bsub.dat")


class TestAbsoluteIntensity(unittest.TestCase):
    def test_reference_glassy_carbon_is_bundled(self):
        reference = read_curve(REFERENCE_GLASSY_CARBON)
        self.assertEqual(len(reference.q), 158)
        self.assertAlmostEqual(reference.q[0], 0.0120496340976507)
        self.assertGreater(reference.intensity[0], 30)   # cm⁻¹ at low q

    def test_read_curve_skips_headers_and_reads_the_applied_coefficient(self):
        path = os.path.join(tempfile.mkdtemp(), "w.dat")
        with open(path, "w") as handle:
            handle.write("# Scaled by Absolute Intensity Coefficient: 2.5000\n"
                         "qName\tIName\tsName\n0.1\t1.0\t0.1\n0.2\t2.0\t0.1\n")
        curve = read_curve(path)
        np.testing.assert_array_equal(curve.q, [0.1, 0.2])
        self.assertEqual(curve.applied_coefficient, 2.5)

    def test_water_recovers_the_known_coefficient(self):
        q = np.linspace(0.0, 1.0, 400)
        intensity = 0.02 * (1 + 0.05 * q - 0.2 * q ** 2 + 0.1 * q ** 3)
        intensity[(q > 0.3) & (q < 0.32)] = 0.0       # empty bins, as MATLAB writes
        result = water_coefficient(Curve(q, intensity))
        self.assertAlmostEqual(result.coefficient, IO_WATER / 0.02, places=9)
        scaled = water_coefficient(Curve(q, intensity, applied_coefficient=3.0))
        self.assertAlmostEqual(scaled.coefficient, 3.0 * IO_WATER / 0.02, places=9)
        self.assertAlmostEqual(scaled.relative, IO_WATER / 0.02, places=9)

    def test_glassy_carbon_recovers_the_known_coefficient(self):
        reference = read_curve(REFERENCE_GLASSY_CARBON)
        q = np.linspace(0.005, 0.5, 600)                # a different q grid
        measured = np.interp(q, reference.q, reference.intensity) / 1.7
        result = glassy_carbon_coefficient(Curve(q, measured))
        self.assertAlmostEqual(result.coefficient, 1.7, delta=0.02)
        self.assertLess(result.spread, 0.02)

    def test_glassy_carbon_partial_overlap_is_not_nan(self):
        reference = read_curve(REFERENCE_GLASSY_CARBON)
        q = np.linspace(0.1, 0.5, 200)                  # starts inside the window
        measured = np.interp(q, reference.q, reference.intensity) / 2.0
        result = glassy_carbon_coefficient(Curve(q, measured))
        self.assertAlmostEqual(result.coefficient, 2.0, delta=0.02)
        with self.assertRaises(ValueError):
            glassy_carbon_coefficient(Curve(np.linspace(0.5, 0.9, 50), np.ones(50)))

    @unittest.skipUnless(os.path.exists(WATER_EXAMPLE), "example water file not present")
    def test_real_water_measurement(self):
        result = water_coefficient(read_curve(WATER_EXAMPLE))
        self.assertAlmostEqual(result.coefficient, 0.8543, places=3)
        self.assertLess(result.spread, 0.05)


if __name__ == "__main__":
    unittest.main()
