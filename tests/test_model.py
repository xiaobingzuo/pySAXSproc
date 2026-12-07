"""Tests for the shared data model."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.model import (  # noqa: E402
    CALIBRANT_STANDARDS,
    DETECTORS,
    ImageOperation,
    LoadedImage,
    ScatteringGeometry,
    Session,
    energy_to_wavelength,
    identify_detector,
    wavelength_to_energy,
)


class TestConstants(unittest.TestCase):
    def test_energy_wavelength_roundtrip(self):
        for energy in (8.0, 12.0, 18.0, 25.0):
            self.assertAlmostEqual(
                wavelength_to_energy(energy_to_wavelength(energy)), energy
            )

    def test_known_wavelength(self):
        # 12.4 keV is almost exactly 1 Angstrom; a classic sanity check.
        self.assertAlmostEqual(energy_to_wavelength(12.398418746), 1.0, places=9)

    def test_detector_identification_by_size(self):
        self.assertEqual(identify_detector((3262, 3108)), "Eiger9M")
        self.assertEqual(identify_detector((1679, 1475)), "Pilatus2M")
        self.assertEqual(identify_detector((619, 487)), "Pilatus300K")
        self.assertEqual(identify_detector((1043, 981)), "Pilatus900K")
        # PEXRpad is 4318x4320, so the *column* count is the identifying size.
        self.assertEqual(identify_detector((4318, 4320)), "PEXRpad")
        self.assertEqual(identify_detector((512, 512)), "Other")

    def test_detector_mat_variable_names(self):
        self.assertEqual(DETECTORS["Eiger9M"].mat_variable_name, "saxs")
        self.assertEqual(DETECTORS["Pilatus2M"].mat_variable_name, "saxs")
        self.assertEqual(DETECTORS["Pilatus300K"].mat_variable_name, "waxs")
        self.assertEqual(DETECTORS["Pilatus900K"].mat_variable_name, "waxs")
        self.assertEqual(DETECTORS["PEXRpad"].mat_variable_name, "laxs")

    def test_agbeh_saxs_is_integer_multiples(self):
        standard = CALIBRANT_STANDARDS["Agbeh_SAXS"]
        self.assertEqual(len(standard.q_values), 9)
        for index, q in enumerate(standard.q_values, start=1):
            self.assertAlmostEqual(q, 0.10763 * index)
        # detQCalib unticks the 9th ring.
        self.assertFalse(standard.enabled[8])
        self.assertEqual(len(standard.active_q()), 8)

    def test_waxs_standards_disable_sixth_ring(self):
        for name in ("Agbeh_WAXS", "Agbeh_WAXS2"):
            self.assertFalse(CALIBRANT_STANDARDS[name].enabled[5], name)

    def test_standards_have_matching_lengths(self):
        for name, standard in CALIBRANT_STANDARDS.items():
            self.assertEqual(
                len(standard.q_values), len(standard.enabled), name
            )


class TestImageOperation(unittest.TestCase):
    def test_identity_by_default(self):
        image = np.arange(6).reshape(2, 3)
        np.testing.assert_array_equal(ImageOperation().apply(image), image)

    def test_operations_follow_matlab_order(self):
        # MATLAB applies fliplr, then transpose, then flipud.
        image = np.arange(6).reshape(2, 3)
        operation = ImageOperation(left_right=True, transpose=True, up_down=True)
        expected = np.flipud(np.fliplr(image).T)
        np.testing.assert_array_equal(operation.apply(image), expected)

    def test_transpose_changes_shape(self):
        image = np.zeros((2, 5))
        self.assertEqual(ImageOperation(transpose=True).apply(image).shape, (5, 2))


class TestScatteringGeometry(unittest.TestCase):
    def test_sdd_in_pixels(self):
        geometry = ScatteringGeometry(sdd_mm=2000.0, pixel_size_mm=0.075)
        self.assertAlmostEqual(geometry.sdd_pixels, 2000.0 / 0.075)

    def test_preset_application(self):
        geometry = ScatteringGeometry()
        geometry.apply_detector_preset("Pilatus2M")
        self.assertEqual(geometry.detector, "Pilatus2M")
        self.assertAlmostEqual(geometry.pixel_size_mm, 0.172)
        self.assertEqual(geometry.rows, 1679)
        self.assertEqual(geometry.columns, 1475)
        self.assertEqual(geometry.detector_code, 1)

    def test_unknown_preset_falls_back_to_other(self):
        geometry = ScatteringGeometry()
        geometry.apply_detector_preset("NoSuchDetector")
        self.assertEqual(geometry.detector, "Other")
        self.assertEqual(geometry.detector_code, -1)


class TestSession(unittest.TestCase):
    def test_set_image_identifies_detector_and_notifies(self):
        session = Session()
        events = []
        session.subscribe(events.append)

        image = LoadedImage(data=np.zeros((1679, 1475)))
        session.set_image(image)

        self.assertIn("image_loaded", events)
        self.assertEqual(session.geometry.detector, "Pilatus2M")
        self.assertEqual(session.geometry.rows, 1679)

    def test_actual_image_size_overrides_preset_size(self):
        # A 1679-row image identifies as Pilatus2M, but if the readout was
        # cropped the real column count must win over the preset's 1475.
        session = Session()
        session.set_image(LoadedImage(data=np.zeros((1679, 800))))
        self.assertEqual(session.geometry.detector, "Pilatus2M")
        self.assertEqual(session.geometry.columns, 800)

    def test_stack_frame_navigation(self):
        session = Session()
        stack = np.arange(3 * 4 * 5, dtype=float).reshape(3, 4, 5)
        session.set_image(LoadedImage(data=stack), identify_detector=False)

        self.assertTrue(session.image.is_stack)
        self.assertEqual(session.image.n_frames, 3)
        self.assertEqual(session.frame_index, 0)

        session.set_frame(2)
        np.testing.assert_array_equal(session.current_frame(), stack[2])

        # Out-of-range indices clamp rather than raise.
        session.set_frame(99)
        self.assertEqual(session.frame_index, 2)
        session.set_frame(-5)
        self.assertEqual(session.frame_index, 0)

    def test_offset_and_mask_applied_to_current_frame(self):
        session = Session()
        session.set_image(
            LoadedImage(data=np.full((4, 4), 10.0)), identify_detector=False
        )
        session.geometry.offset = 3.0
        mask = np.ones((4, 4))
        mask[0, 0] = 0.0
        session.mask = mask

        frame = session.current_frame()
        self.assertAlmostEqual(frame[1, 1], 7.0)
        self.assertAlmostEqual(frame[0, 0], 0.0)

    def test_mismatched_mask_is_ignored(self):
        session = Session()
        session.set_image(
            LoadedImage(data=np.ones((4, 4))), identify_detector=False
        )
        session.mask = np.zeros((2, 2))
        np.testing.assert_array_equal(session.current_frame(), np.ones((4, 4)))



class TestStartDirectory(unittest.TestCase):
    def test_home_then_image_folder_then_user_home(self):
        import tempfile

        session = Session()
        self.assertEqual(session.start_directory(), os.path.expanduser("~"))
        image_dir, home = tempfile.mkdtemp(), tempfile.mkdtemp()
        session.set_image(LoadedImage(data=np.zeros((4, 4)), directory=image_dir),
                          identify_detector=False)
        self.assertEqual(session.start_directory(), image_dir)
        session.home_directory = home
        self.assertEqual(session.start_directory(), home)
        session.home_directory = os.path.join(home, "gone")      # deleted since
        self.assertEqual(session.start_directory(), image_dir)


if __name__ == "__main__":
    unittest.main()
