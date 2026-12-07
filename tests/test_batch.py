"""Tests for Phase 6: batch processing (serials, outliers, damage, ATSAS parsing, pipeline, report)."""

import csv
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from batch_data import N_SHOTS, OUTLIER_SHOT, Q_SAXS, RG, buffer_curve, make_series, sphere  # noqa: E402
from pysaxsproc.batch import (  # noqa: E402
    AtsasError,
    BatchSettings,
    OutlierParams,
    damage_trend,
    find_atsas,
    find_outliers,
    index_folder,
    is_background,
    parse_autorg,
    parse_gnom_out,
    parse_serials,
    run_batch,
)
from pysaxsproc.oned import Curve, read_curve  # noqa: E402

TESTDATA = os.path.join(os.path.dirname(__file__), "..", "testdata")
ATSAS = find_atsas()


def shots(n=10, seed=0, bad=None, kind="scale", amount=0.05, rel=0.003):
    rng = np.random.default_rng(seed)
    result = []
    for k in range(n):
        truth = buffer_curve(Q_SAXS) + 0.2 * sphere(Q_SAXS)
        if k == bad:
            truth = truth * (1 - amount) if kind == "scale" else truth + amount * 0.2 * sphere(Q_SAXS, 150)
        error = rel * truth + 1e-4
        result.append(Curve(Q_SAXS, truth + rng.normal(0, error), error, f"s{k}"))
    return result


class TestSerials(unittest.TestCase):
    def test_both_notations_give_the_same_order(self):
        expected = [1, 2, 3, 4, 5, 8, 25, 26, 27, 28, 29, 30, 12, 13, 14, 15]
        self.assertEqual(parse_serials("1-5,8, 25-30, 12-15"), expected)
        self.assertEqual(parse_serials("1:5;8,25:30,12:15"), expected)

    def test_matlab_step_descending_and_repeats(self):
        self.assertEqual(parse_serials("1:2:7"), [1, 3, 5, 7])
        self.assertEqual(parse_serials("5-3"), [5, 4, 3])
        self.assertEqual(parse_serials("3, 1-4, 3"), [3, 1, 2, 4])

    def test_bad_sequences(self):
        for text in ("", "a-3", "1-", "1:0:5", " ; "):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_serials(text)

    def test_background_names(self):
        self.assertTrue(is_background("Sbuf1_00001"))
        self.assertTrue(is_background("SPBS_BKG_00004.avg"))
        self.assertTrue(is_background("Smybuffer_00002"))
        self.assertFalse(is_background("SlysA_00002"))

    def test_index_folder_groups_and_detectors(self):
        root = make_series(tempfile.mkdtemp(), {7: ("x_y", 1.0, ""), 9: ("buf", 0.0, "")})
        saxs = index_folder(os.path.join(root, "SAXS", "Averaged"), "S")
        self.assertEqual(sorted(saxs), [7, 9])
        group = saxs[7][0]
        self.assertEqual(group.name, "Sx_y_00007")
        self.assertEqual([s.serial2 for s in group.shots], list(range(1, N_SHOTS + 1)))
        waxs = index_folder(os.path.join(root, "WAXS", "Averaged"), "W")
        self.assertEqual(waxs[9][0].name, "Wbuf_00009")
        # W files are ignored when looking for SAXS in a shared folder
        self.assertEqual(index_folder(os.path.join(root, "WAXS", "Averaged"), "S"), {})


class TestOutliers(unittest.TestCase):
    def test_clean_series_has_no_outliers(self):
        for seed in range(10):
            for method in ("chi2", "biosaxs"):
                with self.subTest(seed=seed, method=method):
                    self.assertEqual(find_outliers(shots(seed=seed), OutlierParams(method=method)).outliers, [])

    def test_a_dropped_shot_is_found(self):
        for method in ("chi2", "biosaxs"):
            with self.subTest(method=method):
                self.assertEqual(find_outliers(shots(bad=4, amount=0.03), OutlierParams(method=method)).outliers, [4])

    def test_one_percent_drop_and_aggregate_found_by_chi2(self):
        self.assertEqual(find_outliers(shots(bad=2, amount=0.01, seed=3)).outliers, [2])
        self.assertEqual(find_outliers(shots(bad=6, kind="agg", amount=0.05, seed=4)).outliers, [6])

    def test_two_passes_find_minor_outliers_next_to_severe_ones(self):
        # 45 shots: a half-exposed last shot (severe) and three shots 1.5 % low
        series = shots(n=45, seed=5)
        for k, factor in ((44, 0.45), (41, 0.985), (42, 0.985), (43, 0.985)):
            c = series[k]
            series[k] = Curve(c.q, c.intensity * factor, c.error, c.name)
        result = find_outliers(series)
        self.assertEqual(result.severe, [41, 42, 43, 44])
        self.assertEqual(result.outliers, [41, 42, 43, 44])
        self.assertTrue(all(isinstance(i, int) for i in result.outliers))
        # a minor one that only the second pass catches
        series = shots(n=45, seed=6)
        for k, factor in ((44, 0.45), (40, 0.995)):   # 0.5 %: between 4 and 6 x the 0.1 % floor
            c = series[k]
            series[k] = Curve(c.q, c.intensity * factor, c.error, c.name)
        result = find_outliers(series, OutlierParams(n_severe=6, n_mad=4))
        self.assertEqual(result.severe, [44])
        self.assertEqual(result.minor, [40])

    def test_q_window_limits_the_test(self):
        series = shots(bad=4, kind="agg", amount=0.05)
        self.assertEqual(find_outliers(series, OutlierParams(q1=0.2, q2=0.5)).outliers, [])

    def test_too_few_shots(self):
        result = find_outliers(shots(n=2))
        self.assertEqual(result.outliers, [])
        self.assertIn("fewer than 3", result.note)

    def test_damage_trend(self):
        rising = []
        for k, curve in enumerate(shots(n=8)):
            factor = 1 + 0.01 * k * (Q_SAXS < 0.05)
            rising.append(Curve(curve.q, curve.intensity * factor, curve.error, curve.name))
        trend = damage_trend(rising, list(range(1, 9)), list(range(8)), q1=0.005)
        self.assertGreater(trend.slope, 0)
        self.assertEqual(trend.severity, 3)
        self.assertIn("aggregation", trend.verdict)
        flat = damage_trend(shots(n=8), list(range(1, 9)), list(range(8)), q1=0.005)
        self.assertEqual(flat.severity, 0)
        self.assertIn("no damage", flat.verdict)
        few = damage_trend(shots(n=3), [1, 2, 3], [0, 1, 2], q1=0.005)
        self.assertIn("not tested", few.verdict)


class TestAtsasParsing(unittest.TestCase):
    def test_autorg_ssv(self):
        g = parse_autorg("34.2167 6.82025 0.0530695 8.71312e-05 56 113 0.845142 -0.00084469 x.dat\n")
        self.assertAlmostEqual(g.rg, 34.2167)
        self.assertEqual((g.first, g.last), (56, 113))
        self.assertAlmostEqual(g.quality, 0.845142)
        with self.assertRaises(AtsasError):
            parse_autorg("", "No Rg found for 'x.dat'.")

    def test_gnom_out(self):
        g = parse_gnom_out(os.path.join(TESTDATA, "gnom_example.out"))
        self.assertAlmostEqual(g.rg, 33.50)
        self.assertAlmostEqual(g.rg_err, 0.1469)
        self.assertAlmostEqual(g.i0, 0.05230)
        self.assertAlmostEqual(g.dmax, 101.78)
        self.assertAlmostEqual(g.total_estimate, 0.7221)
        self.assertIn("REASONABLE", g.quality)
        self.assertEqual(g.pr.shape[1], 3)
        self.assertAlmostEqual(g.pr[-1, 0], 101.8)
        self.assertEqual(g.fit.shape[1], 5)

    def test_last_point_and_too_few_points(self):
        from pysaxsproc.batch.atsas import PDDF_Q_MAX, last_point, run_datgnom

        self.assertEqual(PDDF_Q_MAX, 0.35)
        q = np.array([0.01, 0.1, 0.2, 0.35, 0.36, 0.5])
        self.assertEqual(last_point(q, 0.35), 4)
        self.assertEqual(last_point(q, 0.005), 0)
        with self.assertRaises(AtsasError):
            run_datgnom("x.dat", 20.0, "", os.path.join(tempfile.mkdtemp(), "x.out"), first=50, last=55)


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = make_series(tempfile.mkdtemp())
        settings = BatchSettings.defaults(cls.root, "1-3;4:5")
        settings.guinier = settings.pddf = False
        settings.report_name = "batch.docx"
        cls.settings = settings
        cls.progress = []
        cls.batch = run_batch(settings, on_progress=lambda i, n, t: cls.progress.append((i, n, t)))
        cls.by_serial = {r.serial1: r for r in cls.batch.results}
        cls.processed = settings.processed_dir

    def test_roles_and_backgrounds_follow_the_sequence(self):
        roles = [(r.serial1, r.role, r.background) for r in self.batch.results]
        self.assertEqual(roles, [(1, "background", ""), (2, "sample", "Sbuf1_00001"),
                                 (3, "sample", "Sbuf1_00001"), (4, "background", ""),
                                 (5, "sample", "Sbkg2_00004")])

    def test_outlier_shot_rejected_in_saxs_and_waxs(self):
        result = self.by_serial[2]
        self.assertEqual(result.saxs.outliers, [OUTLIER_SHOT])
        self.assertEqual(result.waxs.outliers, [OUTLIER_SHOT])
        with open(result.saxs.avg_path, encoding="utf-8") as handle:
            self.assertIn(f"Outliers scan # : {OUTLIER_SHOT}", handle.read())

    def test_damage_is_flagged(self):
        self.assertGreaterEqual(self.by_serial[3].damage.severity, 2)
        self.assertEqual(self.by_serial[5].damage.severity, 0)

    def test_files_written(self):
        names = set(os.listdir(self.processed))
        for expected in ("Sbuf1_00001.avg", "Wbuf1_00001.avg", "SlysA_00002_bsub.dat", "WlysA_00002_bsub.dat",
                         "SbsaC_00005_bsub.dat", "SlysA_00002_avg.png", "SlysA_00002_bsub.png",
                         "Auto_Avg.log", "Auto_result.log", "batch_summary.csv", "batch.docx"):
            self.assertIn(expected, names)
        self.assertNotIn("Sbuf1_00001_bsub.dat", names)
        self.assertEqual(self.batch.report_path, os.path.join(self.processed, "batch.docx"))

    def test_subtraction_uses_the_latest_background(self):
        result = self.by_serial[5]
        bsub = read_curve(result.saxs.bsub_path)
        sample = read_curve(result.saxs.avg_path)
        background = read_curve(os.path.join(self.processed, "Sbkg2_00004.avg"))
        np.testing.assert_allclose(bsub.intensity, sample.intensity - background.intensity, rtol=1e-6, atol=1e-9)
        self.assertIn("Sbkg2_00004.avg", bsub.header["Background file"])
        self.assertEqual(float(bsub.header["alpha"]), 1.0)
        # the subtracted SAXS is the protein signal: 1.5 * 0.2 * sphere at low q
        self.assertAlmostEqual(bsub.intensity[0] / (0.3 * sphere(Q_SAXS[:1])[0]), 1.0, delta=0.02)

    def test_summary_and_progress(self):
        with open(self.batch.summary_path, encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["serial1"] for r in rows], ["1", "2", "3", "4", "5"])
        self.assertEqual(rows[1]["outliers"], str(OUTLIER_SHOT))
        self.assertEqual(self.progress[0][:2], (0, 5))
        self.assertEqual(self.progress[-1][2], "done")

    def test_report_contents(self):
        import docx

        document = docx.Document(self.batch.report_path)
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("Serial 2: SlysA_00002", text)
        self.assertIn("BACKGROUND", text)
        self.assertEqual(len(document.tables), 1)
        self.assertEqual(len(document.tables[0].rows), 6)
        self.assertGreaterEqual(len(document.inline_shapes), 10)

    def test_missing_serial_and_sample_without_background(self):
        settings = BatchSettings.defaults(self.root, "2, 99")
        settings.guinier = settings.pddf = False
        settings.processed_dir = tempfile.mkdtemp()
        run = run_batch(settings, write_report=False)
        self.assertEqual(run.results[0].role, "sample")
        self.assertIsNone(run.results[0].saxs.bsub)
        self.assertTrue(any("no background" in t for _l, t in run.results[0].messages))
        self.assertEqual(run.results[1].role, "")
        self.assertTrue(any(level == "error" for level, _t in run.results[1].messages))

    def test_stop_ends_the_run(self):
        settings = BatchSettings.defaults(self.root, "1-5")
        settings.guinier = settings.pddf = False
        settings.processed_dir = tempfile.mkdtemp()
        calls = []
        run = run_batch(settings, should_stop=lambda: calls.append(1) or len(calls) > 2, write_report=False)
        self.assertTrue(run.stopped)
        self.assertEqual(len(run.results), 2)


class TestParallelAndFigures(unittest.TestCase):
    """Background assignment, parallel runs equal sequential ones, figures off."""

    SERIES = {1: ("buf", 0.0, ""), 2: ("lysA", 1.0, ""), 3: ("lysB", 2.0, ""), 4: ("bkg", 0.0, ""),
              5: ("bsaC", 1.5, ""), 6: ("bsaD", 1.0, ""), 7: ("bkgbad", 0.0, ""), 8: ("bsaE", 1.0, "")}

    @classmethod
    def setUpClass(cls):
        cls.root = make_series(tempfile.mkdtemp(), cls.SERIES, waxs=False)
        # serial 7 is a background whose files cannot be read: it fails, and
        # sample 8 must fall back to the previous background (serial 4)
        saxs = os.path.join(cls.root, "SAXS", "Averaged")
        for name in os.listdir(saxs):
            if "_00007_" in name:
                with open(os.path.join(saxs, name), "w") as handle:
                    handle.write("not data\n")

    def batch(self, workers=1, figures=True, serials="1-8"):
        settings = BatchSettings.defaults(self.root, serials)
        settings.process_waxs = settings.guinier = settings.pddf = False
        settings.processed_dir = tempfile.mkdtemp()
        settings.workers = workers
        settings.save_figures = figures
        settings.report_name = "r.docx"
        return run_batch(settings)

    def test_plan_jobs_finds_backgrounds_first(self):
        from pysaxsproc.batch.pipeline import plan_jobs

        index = index_folder(os.path.join(self.root, "SAXS", "Averaged"), "S")
        jobs = plan_jobs([2, 1, 3, 4, 5, 99, 7, 8], index)
        self.assertEqual([j.role for j in jobs],
                         ["sample", "background", "sample", "background", "sample", "missing", "background",
                          "sample"])
        self.assertEqual(jobs[0].backgrounds, [])            # before any background
        self.assertEqual(jobs[2].backgrounds, [1])
        self.assertEqual(jobs[4].backgrounds, [3, 1])          # latest first
        self.assertEqual(jobs[7].backgrounds, [6, 3, 1])

    def test_parallel_equals_sequential(self):
        sequential = self.batch(workers=1)
        parallel = self.batch(workers=2)
        self.assertEqual(sequential.workers_used, 1)
        self.assertEqual(parallel.workers_used, 2)
        self.assertEqual([r.serial1 for r in parallel.results], list(range(1, 9)))      # sequence order
        for a, b in zip(sequential.results, parallel.results):
            self.assertEqual((a.name, a.role, a.background), (b.name, b.role, b.background))
            if a.saxs and a.saxs.bsub is not None:
                np.testing.assert_allclose(a.saxs.bsub.intensity, b.saxs.bsub.intensity)
        by_serial = {r.serial1: r for r in parallel.results}
        self.assertEqual(by_serial[3].background, "Sbuf_00001")
        self.assertEqual(by_serial[5].background, "Sbkg_00004")
        self.assertEqual(by_serial[8].background, "Sbkg_00004")    # serial 7 failed
        with open(parallel.summary_path, encoding="utf-8") as handle:
            self.assertEqual([row["serial1"] for row in csv.DictReader(handle)], [str(n) for n in range(1, 9)])

    def test_small_runs_stay_sequential(self):
        run = self.batch(workers=4, serials="1,2")            # 2 serials < 4 workers x 2
        self.assertEqual(run.workers_used, 1)

    def test_broken_worker_pool_finishes_one_at_a_time(self):
        from concurrent.futures.process import BrokenProcessPool

        from pysaxsproc.batch import pipeline

        saved = pipeline._parallel_phases

        def broken(*_args, **_kwargs):
            raise BrokenProcessPool("simulated")

        pipeline._parallel_phases = broken
        try:
            run = self.batch(workers=2)
        finally:
            pipeline._parallel_phases = saved
        self.assertEqual(run.workers_used, 1)
        self.assertIn("one at a time", run.parallel_note)
        self.assertEqual([r.serial1 for r in run.results], list(range(1, 9)))
        self.assertEqual({r.serial1: r.background for r in run.results}[8], "Sbkg_00004")

    def test_figures_off(self):
        run = self.batch(figures=False, serials="1,2")
        self.assertFalse(any(name.endswith(".png") for name in os.listdir(run.settings.processed_dir)))
        self.assertTrue(all(not r.figures for r in run.results))
        import docx

        self.assertEqual(len(docx.Document(run.report_path).inline_shapes), 0)
        self.assertTrue(os.path.isfile(run.results[1].saxs.bsub_path))     # data still written


class TestReportAppend(unittest.TestCase):
    """An existing report is never overwritten: runs are appended."""

    @classmethod
    def setUpClass(cls):
        cls.root = make_series(tempfile.mkdtemp(), {1: ("buf", 0.0, ""), 2: ("lys", 1.0, ""),
                                                    3: ("bkg", 0.0, ""), 4: ("bsa", 1.0, "")}, waxs=False)

    def batch(self, name, serials, folder):
        settings = BatchSettings.defaults(self.root, serials)
        settings.process_waxs = settings.guinier = settings.pddf = False
        settings.processed_dir = folder
        settings.report_name = name
        return run_batch(settings)

    def titles(self, path):
        import docx

        return [p.text for p in docx.Document(path).paragraphs if p.style.name == "Title"]

    def test_docx_runs_are_appended(self):
        folder = tempfile.mkdtemp()
        first = self.batch("rep.docx", "1,2", folder)
        self.assertIn("new report", first.report_note)
        second = self.batch("rep.docx", "3,4", folder)
        self.assertEqual(second.report_path, first.report_path)
        self.assertIn("appended", second.report_note)
        self.assertEqual(len(self.titles(second.report_path)), 2)
        import docx

        text = "\n".join(p.text for p in docx.Document(second.report_path).paragraphs)
        self.assertIn("Serial 2: Slys_00002", text)     # first run kept
        self.assertIn("Serial 4: Sbsa_00004", text)     # second run added

    def test_locked_report_is_not_touched(self):
        import stat

        folder = tempfile.mkdtemp()
        first = self.batch("rep.docx", "1,2", folder)
        size = os.path.getsize(first.report_path)
        os.chmod(first.report_path, stat.S_IREAD)       # stands in for "open in Word"
        try:
            second = self.batch("rep.docx", "3,4", folder)
        finally:
            os.chmod(first.report_path, stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(os.path.getsize(first.report_path), size)
        self.assertNotEqual(second.report_path, first.report_path)
        self.assertRegex(os.path.basename(second.report_path), r"^rep_\d{8}_\d{6}\.docx$")
        self.assertIn("could not add", second.report_note)

    @unittest.skipUnless(os.name == "nt", "Word via COM")
    def test_doc_runs_are_appended_by_word(self):
        try:
            import win32com.client

            win32com.client.DispatchEx("Word.Application").Quit()
        except Exception:
            self.skipTest("Microsoft Word not available")
        folder = tempfile.mkdtemp()
        first = self.batch("rep.doc", "1,2", folder)
        self.assertTrue(first.report_path.endswith("rep.doc"))
        size = os.path.getsize(first.report_path)
        second = self.batch("rep.doc", "3,4", folder)
        self.assertEqual(second.report_path, first.report_path)
        self.assertIn("appended", second.report_note)
        self.assertGreater(os.path.getsize(second.report_path), size)
        with open(second.report_path, "rb") as handle:
            self.assertEqual(handle.read(4), bytes([0xD0, 0xCF, 0x11, 0xE0]))      # still Word 97-2003


@unittest.skipUnless(ATSAS, "ATSAS not found")
class TestWithAtsas(unittest.TestCase):
    def test_guinier_and_pddf_recover_the_sphere(self):
        root = make_series(tempfile.mkdtemp(), {1: ("buf", 0.0, ""), 2: ("prot", 1.0, "")}, waxs=False)
        settings = BatchSettings.defaults(root, "1,2")
        settings.process_waxs = False
        settings.atsas_bin = ATSAS
        settings.report_name = "r.doc"
        run = run_batch(settings)
        result = run.results[1]
        self.assertAlmostEqual(result.guinier.rg, RG, delta=1.0)
        self.assertAlmostEqual(result.gnom.rg, RG, delta=0.5)
        self.assertAlmostEqual(result.gnom.dmax, 2 * 30.0, delta=8.0)
        # fitted q range: from autorg's first point to q_max = 0.35
        bsub = result.saxs.bsub
        self.assertAlmostEqual(result.gnom.fit[0, 0], bsub.q[result.guinier.first - 1], places=4)
        self.assertLessEqual(result.gnom.fit[-1, 0], 0.35 + 1e-6)
        self.assertGreater(result.gnom.fit[-1, 0], 0.33)
        settings.pddf_q_max = 0.25
        settings.report_name = "r2.docx"
        narrower = run_batch(settings).results[1].gnom
        self.assertLessEqual(narrower.fit[-1, 0], 0.25 + 1e-6)
        processed = settings.processed_dir
        for name in ("Sprot_00002_bsub.out", "Sprot_00002_bsub_pr.dat", "Sprot_00002_analysis.png"):
            self.assertTrue(os.path.isfile(os.path.join(processed, name)), name)
        self.assertTrue(run.report_path.endswith((".doc", ".docx")))


if __name__ == "__main__":
    unittest.main()
