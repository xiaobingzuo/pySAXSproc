"""TIFF and other single-file image formats.

Readers are tried in order of preference (tifffile -> imageio -> Pillow) so
the package degrades gracefully in environments missing the optional ones.
"""

from __future__ import annotations

import numpy as np

#: Extensions handled here.  Anything not in this set and not HDF5 is still
#: attempted via the generic reader, matching MATLAB's ``otherwise -> imread``.
TIFF_EXTENSIONS = {".tif", ".tiff"}
GENERIC_EXTENSIONS = {".png", ".bmp", ".jpg", ".jpeg", ".gif", ".img"}


def read_image(path: str) -> np.ndarray:
    """Read a 2-D image file as float64.

    Multi-page TIFFs are returned as ``(n_pages, rows, cols)``; a single page
    is returned 2-D.  RGB images are rejected rather than silently converted,
    because a colour image is never valid detector data and quietly
    greyscaling it would hide a wrong-file mistake.
    """
    data = _read_raw(path)
    data = np.asarray(data)

    if data.ndim == 3 and data.shape[-1] in (3, 4):
        raise ValueError(
            f"{path!r} is an RGB/RGBA image, not detector data. "
            "Scattering images must be single-channel."
        )
    return data.astype(np.float64, copy=False)


def _read_raw(path: str):
    errors: list[str] = []

    try:
        import tifffile  # noqa: PLC0415
    except ImportError:
        errors.append("tifffile not installed")
    else:
        try:
            return tifffile.imread(path)
        except Exception as exc:  # noqa: BLE001 - fall through to next reader
            errors.append(f"tifffile: {exc}")

    try:
        import imageio.v3 as iio  # noqa: PLC0415
    except ImportError:
        errors.append("imageio not installed")
    else:
        try:
            return iio.imread(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"imageio: {exc}")

    try:
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        errors.append("Pillow not installed")
    else:
        try:
            with Image.open(path) as handle:
                return np.array(handle)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Pillow: {exc}")

    raise OSError(
        f"Could not read image {path!r}. Attempts: " + "; ".join(errors)
    )


def read_mask(path: str) -> np.ndarray:
    """Read a good-pixel mask image as a float array of 0.0/1.0.

    The MATLAB toolkit ships masks as BMPs (``Eiger9M_goodpix.bmp`` and
    friends) where non-zero means "good".  Multiplying an image by this mask
    zeroes the bad pixels, which is exactly what ``loadImage`` does.
    """
    data = read_image(path)
    if data.ndim != 2:
        raise ValueError(f"Mask {path!r} must be 2-D, got shape {data.shape}.")
    return (data != 0).astype(np.float64)
