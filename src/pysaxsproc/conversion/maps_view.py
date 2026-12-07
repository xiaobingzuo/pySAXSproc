"""What the "Show maps" window draws -- Qt-free, so it can be tested.

qCalibration had a button that opened one MATLAB figure per map (``qMap``,
``qCMap``, ``qRMap``, ``mask``) to check a setup before using it.  This
module assembles the same maps plus two that answer the questions those
figures left to the eye:

* **Pixels used** -- the mask combined with the sector and the q range: what
  the averaging will actually include.
* **Mask on image** -- the mask's bad pixels tinted over the current image, so
  a mask from the wrong detector, shifted, or upside down is obvious at once.

Every panel is drawn in display orientation (``origin="lower"``, as in the
other tabs) -- not MATLAB's ``imagesc`` default, which shows row 1 at the top
and so draws these maps upside down relative to the viewer.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class MapPanel:
    title: str
    data: np.ndarray            # 2-D, or (rows, cols, 4) RGBA for overlays
    cmap: str = "viridis"
    stats: str = ""
    discrete: bool = False      # 0/1 maps: no colour interpolation, fixed limits


def _range_text(values: np.ndarray, fmt: str = ".4g") -> str:
    finite = values[np.isfinite(values)]
    if not finite.size:
        return "no finite values"
    return f"{format(finite.min(), fmt)} – {format(finite.max(), fmt)}"


def _mask_stats(mask: np.ndarray) -> str:
    bad = int(np.count_nonzero(mask <= 0))
    return f"{bad:,} masked ({100.0 * bad / mask.size:.2f} %)"


def _image_with_mask(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """RGBA: the image in grey (log), masked pixels in magenta."""
    finite = np.where(np.isfinite(image), image, 0.0)
    scaled = np.log10(np.clip(finite, 1.0, None))
    positive = scaled[scaled > 0]
    low, high = (np.percentile(positive, [1, 99.5]) if positive.size else (0.0, 1.0))
    grey = np.clip((scaled - low) / max(high - low, 1e-12), 0, 1)
    rgba = np.empty((*image.shape, 4))
    rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = grey
    rgba[..., 3] = 1.0
    bad = mask <= 0
    rgba[bad] = (1.0, 0.0, 1.0, 1.0)
    return rgba


def panels_for_plan(plan, mask: np.ndarray | None, image: np.ndarray | None = None) -> list[MapPanel]:
    """The current maps -- exactly what Save setup would write."""
    rows, columns = plan.shape
    index = plan.index_map.astype(float)
    outside = int(np.count_nonzero(plan.index_map < 0))
    index[plan.index_map < 0] = np.nan            # shown blank, not as bin 0
    panels = [
        MapPanel("q map (qMap), Å⁻¹", plan.q_map, "viridis", _range_text(plan.q_map)),
        MapPanel("Correction map (qCMap)", plan.correction, "magma",
                 _range_text(plan.correction, ".4e")),
        MapPanel("q-index map (qRMap)", index, "turbo",
                 f"{len(plan.q_array)} bins; {outside:,} pixels outside the q range"
                 if outside else f"{len(plan.q_array)} bins; every pixel in range"),
    ]
    if mask is not None:
        panels.append(MapPanel("Mask (1 = good)", mask, "gray", _mask_stats(mask), True))
    else:
        panels.append(MapPanel("Mask (1 = good)", np.ones(plan.shape), "gray",
                               "no mask — every pixel used", True))
    used = (plan.index_map >= 0)
    effective = plan.effective_mask(mask)
    if effective is not None:
        used &= effective > 0
    panels.append(MapPanel(
        "Pixels used (mask + sector + q range)", used.astype(float), "gray",
        f"{int(used.sum()):,} of {rows * columns:,} pixels used", True))
    if image is not None and image.shape == plan.shape:
        panels.append(MapPanel(
            "Mask on image (magenta = masked)",
            _image_with_mask(image, mask if mask is not None else np.ones(plan.shape)),
            stats="check the mask lines up with gaps and beamstop"))
    return panels


def panels_for_setup_fields(fields: dict, image: np.ndarray | None = None) -> list[MapPanel]:
    """The maps *stored in* a setup file, as MATLAB (or pySAXSproc) saved them.

    ``qRMap`` there is MATLAB's 0-based index with out-of-range pixels set to
    0, so they cannot be told apart from bin 0 -- noted in the stats.
    """
    panels: list[MapPanel] = []

    def array(name):
        value = fields.get(name)
        return value if isinstance(value, np.ndarray) and value.ndim == 2 and value.size else None

    q, corr, index, mask = array("qMap"), array("qCMap"), array("qRMap"), array("mask")
    if q is not None:
        panels.append(MapPanel("Stored q map (qMap), Å⁻¹", q.astype(float), "viridis",
                               _range_text(q.astype(float))))
    if corr is not None:
        panels.append(MapPanel("Stored correction map (qCMap)", corr.astype(float), "magma",
                               _range_text(corr.astype(float), ".4e")))
    if index is not None:
        q_array = np.asarray(fields.get("qArray", []), dtype=float).reshape(-1)
        zero = int(np.count_nonzero(index == 0))
        panels.append(MapPanel(
            "Stored q-index map (qRMap)", index.astype(float), "turbo",
            f"{len(q_array)} bins; {zero:,} px at index 0\n"
            "(MATLAB stores bin 0 and out-of-range alike)"))
    if mask is not None:
        mask = (mask > 0).astype(float)
        panels.append(MapPanel("Stored mask (1 = good)", mask, "gray", _mask_stats(mask), True))
        if image is not None and image.shape == mask.shape:
            panels.append(MapPanel("Stored mask on current image (magenta = masked)",
                                   _image_with_mask(image, mask),
                                   stats="check the mask lines up with gaps and beamstop"))
        elif image is not None:
            panels.append(MapPanel(
                "Stored mask on current image", np.zeros((2, 2)), "gray",
                f"cannot overlay: mask {mask.shape[1]} × {mask.shape[0]}, image "
                f"{image.shape[1]} × {image.shape[0]}"))
    return panels
