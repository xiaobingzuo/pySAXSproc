"""Tests for Phase 5: background subtraction of averaged 1-D curves."""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.oned import Curve, read_curve  # noqa: E402
from pysaxsproc.oned.subtract import (  # noqa: E402
    background_on_sample_q,
    bsub_name,
    bsub_path,
    scaled_background,
    subtract,
    write_bsub,
)


def curve(q, intensity, error=None, name="c"):
    q = np.asarray(q, float)
    intensity = np.asarray(intensity, float)
    error = np.full_like(q, 0.1) if error is None else np.asarray(error, float)
    return Curve(q=q, intensity=intensity, error=error, name=name)


class TestSubtract(unittest.TestCase):
    def test_same_grid_formula_and_errors(self):
        q = np.linspace(0.01, 0.5, 50)
        sample = curve(q, 3.0 + q, np.full(50, 0.3), "s1.dat")
        background = curve(q, 2.0 + q, np.full(50, 0.4), "buffer.dat")
        result = subtract(sample, background, alpha=0.95, beta=0.02)
        np.testing.assert_allclose(result.q, q)
        np.testing.assert_allclose(result.intensity, 3.0 + q - 0.95 * (2.0 + q) - 0.02)
        np.testing.assert_allclose(result.error, np.sqrt(0.3 ** 2 + (0.95 * 0.4) ** 2))
        self.assertEqual(result.name, "s1_bsub")

    def test_defaults_are_plain_difference(self):
        q = np.linspace(0.01, 0.5, 20)
        result = subtract(curve(q, 5 * q), curve(q, 2 * q))
        np.testing.assert_allclose(result.intensity, 3 * q)

    def test_background_interpolated_on_overlap_only(self):
        sample = curve(np.linspace(0.0, 1.0, 101), np.ones(101) * 10)
        bq = np.linspace(0.2, 0.8, 13)
        background = curve(bq[::-1], 2 * bq[::-1])  # unsorted on purpose
        inside, bg_i, _bg_e = background_on_sample_q(sample, background)
        self.assertAlmostEqual(sample.q[inside][0], 0.2)
        self.assertAlmostEqual(sample.q[inside][-1], 0.8)
        result = subtract(sample, background)
        np.testing.assert_allclose(result.intensity, 10 - 2 * result.q, atol=1e-12)
        np.testing.assert_allclose(bg_i, 2 * sample.q[inside], atol=1e-12)

    def test_no_overlap_raises(self):
        with self.assertRaises(ValueError):
            subtract(curve([0.1, 0.2], [1, 1]), curve([0.5, 0.6], [1, 1]))

    def test_scaled_background(self):
        q = np.linspace(0.01, 0.5, 10)
        sample, background = curve(q, 4 * q), curve(q, 2 * q, name="buf")
        scaled = scaled_background(sample, background, 1.1, 0.0)
        np.testing.assert_allclose(scaled.intensity, 2.2 * q)
        # sample - scaled background is exactly the subtracted curve
        np.testing.assert_allclose(sample.intensity - scaled_background(sample, background, 1.1, 0.3).intensity,
                                   subtract(sample, background, 1.1, 0.3).intensity)
        self.assertIn("1.1", scaled.name)

    def test_names_and_paths(self):
        self.assertEqual(bsub_name("/x/y/S001_avg.dat"), "S001_avg_bsub")
        self.assertEqual(bsub_name("sample.txt"), "sample_bsub")
        folder = os.path.join(tempfile.gettempdir(), "data")
        self.assertEqual(bsub_path(os.path.join(folder, "s.dat")), os.path.join(folder, "s_bsub.dat"))
        self.assertEqual(bsub_path(os.path.join(folder, "s.dat"), "/out"), os.path.join("/out", "s_bsub.dat"))

    def test_written_file_header_and_round_trip(self):
        folder = tempfile.mkdtemp()
        q = np.linspace(0.01, 0.5, 30)
        sample, background = curve(q, 3 + q, name="s.dat"), curve(q, 2 + q, name="b.dat")
        result = subtract(sample, background, 1.02, -0.001)
        path = bsub_path(os.path.join(folder, "s.dat"))
        write_bsub(path, result, os.path.join(folder, "s.dat"), os.path.join(folder, "b.dat"), 1.02, -0.001)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("Sample file : " + os.path.join(folder, "s.dat"), text)
        self.assertIn("Background file : " + os.path.join(folder, "b.dat"), text)
        self.assertIn("alpha : 1.020000", text)
        self.assertIn("beta : -0.001", text)
        back = read_curve(path)
        np.testing.assert_allclose(back.q, result.q, rtol=1e-5)
        np.testing.assert_allclose(back.intensity, result.intensity, rtol=1e-5)
        np.testing.assert_allclose(back.error, result.error, rtol=1e-5)


if __name__ == "__main__":
    unittest.main()
