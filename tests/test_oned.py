"""Tests for Phase 4: Log files, averaging (SAXSLee) and SAXS/WAXS merging (SWAXSmerge)."""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from oned_data import ALPHA, BETA, Q_SAXS, Q_WAXS, make_folder, truth  # noqa: E402
from pysaxsproc.oned import (  # noqa: E402
    Curve,
    DataFolders,
    MergeError,
    append_merge_log,
    average_curves,
    build_merged,
    common_name,
    default_q_range,
    fit_merge,
    group_measurements,
    mean_metadata,
    merged_name,
    parse_log,
    parse_name,
    read_curve,
    stems_in_folder,
    write_average,
)


class TestLogAndNames(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.log = make_folder(self.root)

    def test_parse_name(self):
        name = parse_name("Smy_sample_2_00028_00004")
        self.assertEqual((name.detector, name.sample, name.serial1, name.serial2),
                         ("S", "my_sample_2", "00028", "00004"))
        self.assertEqual(parse_name("Sweird").serial1, "")
        self.assertEqual(parse_name("Ppe_00030_00001").detector, "P")

    def test_parse_log(self):
        entries, beamline = parse_log(self.log)
        self.assertEqual(beamline, "12IDB")
        stems = [e.stem for e in entries]
        self.assertEqual(len(stems), 6)                     # repeat line ignored
        self.assertEqual(stems[0], "Stest239_00028_00001")  # extension stripped
        self.assertEqual(entries[0].date, "Tue Mar 01 10:00:00 2022")

    def test_grouping(self):
        stems = [e.stem for e in parse_log(self.log)[0]]
        groups = group_measurements(stems)
        self.assertEqual([g.key for g in groups],
                         ["Stest239_00028", "Sbuffer_00029", "Ppe_00030"])
        self.assertEqual(len(groups[0].shots), 3)
        shuffled = group_measurements(["Sa_00001_00003", "Sa_00001_00001", "Sa_00001_00002"])
        self.assertEqual(shuffled[0].shots, ["Sa_00001_00001", "Sa_00001_00002", "Sa_00001_00003"])
        # A WAXS file is folded into its SAXS twin's entry, but listed when alone.
        self.assertEqual([g.key for g in group_measurements(["Sa_00001_00001", "Wa_00001_00001"])],
                         ["Sa_00001"])
        self.assertEqual(len(group_measurements(["Wa_00001_00001"])), 1)

    def test_folders(self):
        folders = DataFolders.defaults(self.root)
        self.assertEqual(folders.saxs_file("Sx_00001_00001"),
                         os.path.join(self.root, "SAXS", "Averaged", "Sx_00001_00001.dat"))
        self.assertEqual(folders.waxs_file("Sx_00001_00001"),
                         os.path.join(self.root, "WAXS", "Averaged", "Wx_00001_00001.dat"))
        self.assertIsNone(folders.waxs_file("Px_00001_00001"))
        self.assertEqual(folders.saxs_file("Px_1_1"), os.path.join(self.root, "PE", "Averaged", "Px_1_1.dat"))
        self.assertEqual(folders.meta_file("Sx_00001_00001"),
                         os.path.join(self.root, "Log", "Lx_00001_00001.meta"))
        self.assertEqual(len(stems_in_folder(folders.saxs)), 5)


class TestOpenAnyFolder(unittest.TestCase):
    def test_files_listed_and_names(self):
        from pysaxsproc.oned.logfile import files_in_folder, strip_data_extension

        folder = tempfile.mkdtemp()
        for name in ("Stest_00028.avg", "Wtest_00028.avg", "b.TXT", "c.chi", "notes.log",
                     "plot.png", "Ssample1.5_00028_00001.dat"):
            open(os.path.join(folder, name), "w").close()
        self.assertEqual(files_in_folder(folder),
                         ["b.TXT", "c.chi", "Ssample1.5_00028_00001.dat", "Stest_00028.avg",
                          "Wtest_00028.avg"])
        self.assertEqual(strip_data_extension("Stest_00028.avg"), "Stest_00028")
        self.assertEqual(strip_data_extension("Ssample1.5_00028_00001"), "Ssample1.5_00028_00001")
        name = parse_name("Ssample1.5_00028_00001.dat")
        self.assertEqual((name.sample, name.serial1, name.serial2), ("sample1.5", "00028", "00001"))
        groups = group_measurements(files_in_folder(folder))
        self.assertIn("Stest_00028.avg", [g.key for g in groups])
        self.assertNotIn("Wtest_00028.avg", [g.key for g in groups])   # folded into its S twin

    def test_single_folder_paths_and_output(self):
        root = tempfile.mkdtemp()
        processed = os.path.join(root, "Processed")
        folders = DataFolders.single_folder(processed)
        self.assertEqual(folders.saxs_file("Sa_1.avg"), os.path.join(processed, "Sa_1.avg"))
        self.assertEqual(folders.waxs_file("Sa_1.avg"), os.path.join(processed, "Wa_1.avg"))
        self.assertIsNone(folders.waxs_file("Wa_1.avg"))
        self.assertEqual(folders.merged, os.path.join(root, "SWAXS", "Merged"))
        averaged = DataFolders.single_folder(os.path.join(root, "SAXS", "Averaged"))
        self.assertEqual(averaged.processed, os.path.join(root, "Processed"))


class TestCurvesAndAveraging(unittest.TestCase):
    def test_read_curve_variants(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "two.dat")
        with open(path, "w") as handle:
            handle.write("% sample : water\nq I\n0 0\n0.1 4\n0.2 9\n")
        curve = read_curve(path)
        np.testing.assert_allclose(curve.q, [0.1, 0.2])         # all-zero row dropped
        np.testing.assert_allclose(curve.error, [2, 3])         # sqrt(|I|) for 2 columns
        self.assertEqual(curve.header["sample"], "water")
        with open(path, "w") as handle:
            handle.write("0.1 4 0.5 99\n0.2 9 0.6 99\n")
        np.testing.assert_allclose(read_curve(path).error, [0.5, 0.6])   # 4th column ignored

    def test_average_matches_saxslee_formula(self):
        q = np.linspace(0.01, 0.1, 5)
        curves = [Curve(q, np.full(5, v), np.full(5, e), f"Sx_00001_0000{i}")
                  for i, (v, e) in enumerate([(1.0, 0.1), (2.0, 0.2), (6.0, 0.2)], start=1)]
        result = average_curves(curves)
        np.testing.assert_allclose(result.curve.intensity, 3.0)
        np.testing.assert_allclose(result.curve.error, np.sqrt(0.01 + 0.04 + 0.04) / 3)
        self.assertEqual(result.curve.name, "Sx_00001")
        self.assertFalse(result.interpolated)

    def test_different_q_grid_is_interpolated_and_flagged(self):
        q = np.linspace(0.01, 0.1, 10)
        a = Curve(q, 2 * q, 0.01 * np.ones(10), "Sa_1_1")
        b = Curve(q + 0.001, 2 * (q + 0.001), 0.01 * np.ones(10), "Sa_1_2")
        result = average_curves([a, b])
        self.assertTrue(result.interpolated)
        np.testing.assert_allclose(result.curve.intensity, 2 * result.curve.q, rtol=1e-9)

    def test_common_name(self):
        self.assertEqual(common_name(["Stest_00028_00001", "Stest_00028_00002"]), "Stest_00028")
        self.assertEqual(common_name(["Stest_00028_00001"]), "Stest_00028")
        self.assertEqual(common_name(["Sa_00001_00001", "Sa_00002_00001"]), "Sa")

    def test_avg_file_header(self):
        q = np.linspace(0.01, 0.1, 3)
        average = average_curves([Curve(q, q, q, "Sa_1_1"), Curve(q, q, q, "Sa_1_2")], "Sa_1")
        meta = type("M", (), {"transmitted": 100.0, "incident": None, "energy_kev": 13.3,
                              "exposure_s": 1.0})
        path = os.path.join(tempfile.mkdtemp(), "Sa_1.avg")
        write_average(path, average, mean_metadata([meta, meta]))
        with open(path) as handle:
            text = handle.read()
        self.assertIn("% phd : 100.000", text)
        self.assertIn("% Filename :  Sa_1_1; Sa_1_2;", text)
        np.testing.assert_allclose(read_curve(path).intensity, q)


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.saxs = Curve(Q_SAXS, truth(Q_SAXS), 0.001 * np.ones_like(Q_SAXS), "Sx_00001_00001")
        self.waxs = Curve(Q_WAXS, (truth(Q_WAXS) + BETA) / ALPHA,
                          0.0004 * np.ones_like(Q_WAXS), "Wx_00001_00001")

    def test_recovers_alpha_and_beta(self):
        q1, q2 = default_q_range(self.saxs, self.waxs)
        self.assertEqual((q1, q2), (0.6, 0.9))
        fit = fit_merge(self.saxs, self.waxs, q1, q2)
        self.assertAlmostEqual(fit.alpha, ALPHA, delta=0.002)
        self.assertAlmostEqual(fit.beta, BETA, delta=1e-4)
        merged = build_merged(self.saxs, self.waxs, q1, fit)
        np.testing.assert_allclose(merged.intensity, truth(merged.q), rtol=1e-4)
        self.assertTrue(np.all(np.diff(merged.q) >= 0))
        self.assertEqual(merged.q.max(), 3.0)

    def test_fixed_parameters(self):
        fit_a = fit_merge(self.saxs, self.waxs, 0.6, 0.9, fix_alpha=True, alpha=ALPHA)
        self.assertEqual(fit_a.alpha, ALPHA)
        self.assertAlmostEqual(fit_a.beta, BETA, delta=1e-5)
        fit_b = fit_merge(self.saxs, self.waxs, 0.6, 0.9, fix_beta=True, beta=BETA)
        self.assertAlmostEqual(fit_b.alpha, ALPHA, delta=1e-4)
        both = fit_merge(self.saxs, self.waxs, 0.6, 0.9, True, True, 3.0, 0.5)
        self.assertEqual((both.alpha, both.beta), (3.0, 0.5))
        merged = build_merged(self.saxs, self.waxs, 0.6, both)
        high = merged.q > 0.6
        np.testing.assert_allclose(merged.error[high], 3.0 * 0.0004)   # no fit uncertainty

    def test_bad_window(self):
        with self.assertRaises(MergeError):
            fit_merge(self.saxs, self.waxs, 0.9, 0.6)
        with self.assertRaises(MergeError):
            fit_merge(self.saxs, self.waxs, 0.89, 0.895)

    def test_names_and_log(self):
        self.assertEqual(merged_name("Stest239_00028"), "SWtest239_00028")
        folder = tempfile.mkdtemp()
        fit = fit_merge(self.saxs, self.waxs, 0.6, 0.9)
        append_merge_log(folder, "Sa", "Wa", fit, 0.6, 0.9)
        path = append_merge_log(folder, "Sb", "Wb", fit, 0.6, 0.9)
        with open(path) as handle:
            lines = handle.read().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("% SAXS_file"))


if __name__ == "__main__":
    unittest.main()
