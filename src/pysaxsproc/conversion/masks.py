"""Mask making -- the Qt-free half of the Mask tab (replaces ``maskmaker``).

Conventions, all as in the MATLAB toolkit:

* A mask is ``1`` for a good pixel and ``0`` for a masked one.
* Mask files are stored in **display orientation** -- the same flipped frame
  the viewer shows.  ``generateGoodPixelMap2.m`` and ``genNewPixelMask.m``
  write ``flipud(...)`` of the raw-orientation map, and ``maskmaker`` saves
  the array it drew on the flipped image as-is.  So masks are written and
  read without any flip, and line up with the displayed image.
* A *selection* is a boolean array of the pixels a tool picked.  "Mask
  selection" sets them to 0 (maskmaker's *Add to mask*), "Unmask selection"
  sets them to 1 (*Remove from mask*).

Coordinates here are 0-based array indices -- ``(column, row)`` of a pixel
centre -- which is what the canvas reports.  No 1-based MATLAB coordinates
are stored, so none are needed.
"""

from __future__ import annotations

import numpy as np


def _centres(shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    rows, columns = shape
    row, column = np.mgrid[0:rows, 0:columns]
    return column.astype(float), row.astype(float)


def polygon_selection(shape: tuple[int, int], vertices) -> np.ndarray:
    """Pixels whose centre lies inside the polygon (``(n, 2)`` of x, y)."""
    from matplotlib.path import Path  # local: matplotlib only needed here

    vertices = np.asarray(vertices, dtype=float)
    if len(vertices) < 3:
        return np.zeros(shape, dtype=bool)
    rows, columns = shape
    # Only test pixels inside the polygon's bounding box -- a 9-megapixel
    # detector with a small polygon would otherwise test every pixel.
    x0 = max(int(np.floor(vertices[:, 0].min())), 0)
    x1 = min(int(np.ceil(vertices[:, 0].max())), columns - 1)
    y0 = max(int(np.floor(vertices[:, 1].min())), 0)
    y1 = min(int(np.ceil(vertices[:, 1].max())), rows - 1)
    selection = np.zeros(shape, dtype=bool)
    if x1 < x0 or y1 < y0:
        return selection
    row, column = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
    inside = Path(vertices).contains_points(
        np.column_stack([column.ravel(), row.ravel()])
    )
    selection[y0 : y1 + 1, x0 : x1 + 1] = inside.reshape(row.shape)
    return selection


def circle_selection(shape: tuple[int, int], centre_x: float, centre_y: float, radius: float) -> np.ndarray:
    column, row = _centres(shape)
    return (column - centre_x) ** 2 + (row - centre_y) ** 2 <= radius ** 2


def rectangle_selection(shape: tuple[int, int], x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    column, row = _centres(shape)
    return (
        (column >= min(x0, x1)) & (column <= max(x0, x1))
        & (row >= min(y0, y1)) & (row <= max(y0, y1))
    )


def threshold_selection(
    image: np.ndarray,
    below: float | None = None,
    above: float | None = None,
) -> np.ndarray:
    """Pixels with value ``< below`` or ``> above`` (maskmaker's threshold).

    Non-finite pixels are always selected: they are never usable data.
    """
    selection = ~np.isfinite(image)
    if below is not None:
        selection |= image < below
    if above is not None:
        selection |= image > above
    return selection


def apply_selection(mask: np.ndarray, selection: np.ndarray, *, masked: bool) -> np.ndarray:
    """Return a new mask with the selection set to 0 (``masked``) or 1."""
    result = np.array(mask, dtype=np.float64, copy=True)
    result[selection] = 0.0 if masked else 1.0
    return result


def empty_mask(shape: tuple[int, int]) -> np.ndarray:
    """All pixels good."""
    return np.ones(shape, dtype=np.float64)


def combine(mask_a: np.ndarray, mask_b: np.ndarray) -> np.ndarray:
    """A pixel is good only if good in both -- ``combineMask.m``."""
    if mask_a.shape != mask_b.shape:
        raise ValueError(f"masks differ in shape: {mask_a.shape} vs {mask_b.shape}")
    return ((mask_a > 0) & (mask_b > 0)).astype(np.float64)


def write_mask(path: str, mask: np.ndarray) -> None:
    """Save as a 1-bit image, display orientation, non-zero = good.

    BMP like the MATLAB toolkit by default; the extension picks the format
    (``.tif``/``.png`` also work).
    """
    from PIL import Image

    Image.fromarray(np.asarray(mask > 0, dtype=np.uint8) * 255).convert("1").save(path)


def mask_summary(mask: np.ndarray | None) -> str:
    if mask is None:
        return "no mask (all pixels used)"
    bad = int(np.count_nonzero(mask <= 0))
    return f"{bad:,} masked pixels ({100.0 * bad / mask.size:.2f} %)"
