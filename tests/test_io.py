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


@unittest.skipUnless(__import__("importlib").util.find_spec("h5py"), "h5py not installed")
class TestLazyStack(unittest.TestCase):
    """HDF5 stacks are read frame by frame, on demand (a 202-frame Eiger file
    would otherwise take 4 GB and seconds to open)."""

    def setUp(self):
        import h5py

        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.raw = np.arange(5 * 4 * 3, dtype=np.int32).reshape(5, 4, 3)
        self.path = os.path.join(self.tmpdir.name, "stack_00001.h5")
        with h5py.File(self.path, "w") as handle:
            handle.create_dataset("entry/data/data", data=self.raw, chunks=(1, 4, 3))

    def test_frames_are_read_on_demand_in_display_orientation(self):
        from pysaxsproc.io.hdf5 import LazyStack

        loaded = load_image(self.path)
        self.assertIsInstance(loaded.data, LazyStack)
        self.assertTrue(loaded.is_stack)
        self.assertEqual(loaded.n_frames, 5)
        self.assertEqual(loaded.frame_shape, (4, 3))
        for index in (0, 3, 4):
            np.testing.assert_array_equal(loaded.frame(index), np.flipud(self.raw[index]).astype(float))
        self.assertEqual(loaded.frame(2).dtype, np.float64)
        np.testing.assert_array_equal(np.asarray(loaded.data), self.raw[:, ::-1, :].astype(float))
        np.testing.assert_array_equal(loaded.data[-1], np.flipud(self.raw[4]))
        with self.assertRaises(IndexError):
            loaded.data[5]

    def test_image_operation_per_frame_and_shape_follows_transpose(self):
        loaded = load_image(self.path, operation=ImageOperation(transpose=True))
        self.assertEqual(loaded.frame_shape, (3, 4))
        expected = ImageOperation(transpose=True).apply(np.flipud(self.raw[1]).astype(float))
        np.testing.assert_array_equal(loaded.frame(1), expected)

    def test_cache_keeps_the_last_frames_and_pickles_empty(self):
        import pickle

        stack = load_image(self.path).data
        first = stack[0]
        self.assertIs(stack[0], first)                      # cached
        for index in range(1, 5):
            stack[index]
        self.assertLessEqual(len(stack._cache), stack.cache_size)
        copy = pickle.loads(pickle.dumps(stack))
        self.assertEqual(len(copy._cache), 0)
        np.testing.assert_array_equal(copy[2], stack[2])

    def test_single_frame_stack_is_a_plain_image(self):
        import h5py

        path = os.path.join(self.tmpdir.name, "one_00001.h5")
        with h5py.File(path, "w") as handle:
            handle.create_dataset("entry/data/data", data=self.raw[:1])
        loaded = load_image(path)
        self.assertIsInstance(loaded.data, np.ndarray)
        self.assertFalse(loaded.is_stack)
        np.testing.assert_array_equal(loaded.data, np.flipud(self.raw[0]))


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
