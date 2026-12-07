"""Tests for image loading, orientation, and beamline detection."""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pysaxsproc.io import detect_layout, lix_entry, load_image  # noqa: E402
from pysaxsproc.io.beamline import H5Probe  # noqa: E402
from pysaxsproc.model import ImageOperation  # noqa: E402


class FakeProbe(H5Probe):
    """In-memory stand-in for an HDF5 file, so sniffing is testable w/o h5py."""

    def __init__(self, datasets=None, strings=None, attributes=None, groups=None):
        self._datasets = set(datasets or ())
        self._strings = dict(strings or {})
        self._attributes = dict(attributes or {})
        self._groups = list(groups or ())

    def has_dataset(self, path):
        return path in self._datasets or path in self._strings

    def read_string(self, path):
        return self._strings.get(path)

    def read_attribute(self, path, name):
        return self._attributes.get((path, name))

    def top_level_groups(self):
        return list(self._groups)


class TestBeamlineDetection(unittest.TestCase):
    def test_dp_dataset_wins_first(self):
        layout = detect_layout(FakeProbe(datasets={"/dp"}))
        self.assertEqual(layout.beamline, "dp")
        self.assertEqual(layout.entry, "/dp")
        self.assertFalse(layout.needs_group_choice)

    def test_aps_12idb_via_facility_string(self):
        probe = FakeProbe(
            strings={"/entry/instrument/source/facility_beamline": "12-ID-B"}
        )
        layout = detect_layout(probe)
        self.assertEqual(layout.beamline, "12-ID-B")
        self.assertEqual(layout.entry, "/entry/data/data")

    def test_facility_string_is_stripped(self):
        probe = FakeProbe(
            strings={"/entry/instrument/source/facility_beamline": "  12-ID-C \n"}
        )
        self.assertEqual(detect_layout(probe).beamline, "12-ID-C")

    def test_lix_detected_by_root_attribute(self):
        probe = FakeProbe(
            attributes={("/", "detectors"): ["pil1M", "pilW2"]},
            groups=["sample_a", "sample_b"],
        )
        layout = detect_layout(probe)
        self.assertEqual(layout.beamline, "NSLSII-LiX")
        self.assertTrue(layout.needs_group_choice)
        self.assertEqual(layout.candidate_groups, ("sample_a", "sample_b"))

    def test_unknown_falls_back_to_12id(self):
        layout = detect_layout(FakeProbe())
        self.assertEqual(layout.beamline, "12-ID")
        self.assertEqual(layout.entry, "/entry/data/data")

    def test_probe_order_dp_beats_facility(self):
        # A file with both must resolve to 'dp', matching MATLAB's order.
        probe = FakeProbe(
            datasets={"/dp"},
            strings={"/entry/instrument/source/facility_beamline": "12-ID-B"},
        )
        self.assertEqual(detect_layout(probe).beamline, "dp")

    def test_lix_entry_paths(self):
        self.assertEqual(
            lix_entry("sample_a", "SAXS"),
            ("NSLSII-LiX", "/sample_a/pil/data/pil1M_image"),
        )
        self.assertEqual(
            lix_entry("/sample_a/", "WAXS"),
            ("NSLSII-LiX-WAXS", "/sample_a/pil/data/pilW2_image"),
        )


class TestImageLoading(unittest.TestCase):
    """Round-trip through a real file on disk, using whichever reader exists."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def _write_png(self, array):
        """Write a uint16 greyscale image; PNG is always available via Pillow."""
        from PIL import Image

        path = os.path.join(self.tmpdir.name, "frame.png")
        Image.fromarray(array.astype(np.uint16)).save(path)
        return path

    def test_loader_flips_vertically_like_matlab(self):
        # Distinct row values make the flip unambiguous.
        raw = np.array([[1, 1, 1], [2, 2, 2], [3, 3, 3]], dtype=np.uint16)
        path = self._write_png(raw)

        loaded = load_image(path)

        # MATLAB stores flipud(raw): the file's last row becomes row 0.
        np.testing.assert_array_equal(loaded.data, np.flipud(raw))
        self.assertAlmostEqual(loaded.data[0, 0], 3.0)

    def test_metadata_fields_populated(self):
        path = self._write_png(np.zeros((4, 4)))
        loaded = load_image(path)
        self.assertEqual(loaded.name, "frame.png")
        self.assertEqual(loaded.directory, self.tmpdir.name)
        self.assertEqual(loaded.data.dtype, np.float64)
        self.assertFalse(loaded.is_stack)
        self.assertEqual(loaded.n_frames, 1)

    def test_image_operation_applied_after_flip(self):
        raw = np.array([[1, 2], [3, 4]], dtype=np.uint16)
        path = self._write_png(raw)

        loaded = load_image(path, operation=ImageOperation(left_right=True))
        expected = np.fliplr(np.flipud(raw.astype(float)))
        np.testing.assert_array_equal(loaded.data, expected)

    def test_rgb_image_is_rejected(self):
        from PIL import Image

        path = os.path.join(self.tmpdir.name, "colour.png")
        Image.fromarray(np.zeros((4, 4, 3), dtype=np.uint8)).save(path)

        with self.assertRaises(ValueError) as caught:
            load_image(path)
        self.assertIn("RGB", str(caught.exception))

    def test_missing_file_raises(self):
        with self.assertRaises(OSError):
            load_image(os.path.join(self.tmpdir.name, "nope.png"))


class TestStackOrientation(unittest.TestCase):
    """The 3-D flip must act per-frame, never reorder frames."""

    def test_stack_flip_preserves_frame_order(self):
        from pysaxsproc.io.loader import _to_display_orientation

        stack = np.arange(2 * 3 * 2, dtype=float).reshape(2, 3, 2)
        flipped = _to_display_orientation(stack)

        self.assertEqual(flipped.shape, stack.shape)
        for index in range(stack.shape[0]):
            np.testing.assert_array_equal(flipped[index], np.flipud(stack[index]))

    def test_rejects_wrong_dimensionality(self):
        from pysaxsproc.io.loader import _to_display_orientation

        with self.assertRaises(ValueError):
            _to_display_orientation(np.zeros((2, 2, 2, 2)))


if __name__ == "__main__":
    unittest.main()
