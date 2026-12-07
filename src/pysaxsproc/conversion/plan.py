"""Everything derived from geometry + settings that a conversion needs.

A :class:`ConversionPlan` holds the q map, correction map, q array, q-index
map and sector mask for one detector shape.  :func:`build_plan` reuses the
expensive parts of a previous plan when only cheaper inputs changed --
editing the q bins should not recompute a 9-megapixel q map.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..calibration.tilt import TiltGeometry
from ..model.settings import ConversionSettings
from .maps import correction_map, q_index_map, q_map, sector_mask
from .qbins import QArrayError, make_q_array, pixel_bin_count


@dataclass
class ConversionPlan:
    geometry: TiltGeometry
    shape: tuple[int, int]
    q_map: np.ndarray
    correction: np.ndarray
    q_array: np.ndarray
    index_map: np.ndarray
    #: Pixels kept by the sector setting, or None when no sector is used.
    sector: np.ndarray | None
    q_key: tuple
    sector_key: tuple

    @property
    def q_range(self) -> tuple[float, float]:
        return float(np.nanmin(self.q_map)), float(np.nanmax(self.q_map))

    def effective_mask(self, mask: np.ndarray | None) -> np.ndarray | None:
        """The session mask combined with the sector, as qCalibration did."""
        if mask is not None and mask.shape != self.shape:
            raise ValueError(
                f"mask is {mask.shape[1]} × {mask.shape[0]} px but the detector "
                f"is {self.shape[1]} × {self.shape[0]} px"
            )
        if self.sector is None:
            return mask
        base = np.ones(self.shape) if mask is None else mask
        return np.where(self.sector, base, 0.0)


def _q_key(settings: ConversionSettings, q_range: tuple[float, float], pixel_bins: int) -> tuple:
    q_min, q_max = (q_range if settings.q_range_auto else (settings.q_min, settings.q_max))
    return (settings.q_mode, q_min, q_max, int(settings.q_num), tuple(settings.comb), pixel_bins)


def _sector_key(settings: ConversionSettings, geometry: TiltGeometry) -> tuple:
    if not settings.sector_on:
        return (False,)
    return (True, settings.sector_start, settings.sector_end, settings.sector_exclude,
            geometry.beam_x, geometry.beam_y)


def resolved_q_limits(settings: ConversionSettings, q_range: tuple[float, float]) -> tuple[float, float]:
    """The q min/max actually used: the detector's range when set to auto."""
    if settings.q_range_auto:
        return q_range
    return settings.q_min, settings.q_max


def build_plan(
    geometry: TiltGeometry,
    settings: ConversionSettings,
    shape: tuple[int, int],
    previous: ConversionPlan | None = None,
) -> ConversionPlan:
    """Build (or update) the plan.  Raises ``QArrayError`` for bad q settings."""
    shape = tuple(int(n) for n in shape)
    if previous is not None and previous.geometry == geometry and previous.shape == shape:
        qmap, correction = previous.q_map, previous.correction
    else:
        qmap, correction = q_map(geometry, shape), correction_map(geometry, shape)
        previous = None

    q_range = (float(np.nanmin(qmap)), float(np.nanmax(qmap)))
    pixel_bins = pixel_bin_count(geometry.beam_x, geometry.beam_y, *shape)
    q_key = _q_key(settings, q_range, pixel_bins)
    if previous is not None and previous.q_key == q_key:
        q_array, index_map = previous.q_array, previous.index_map
    else:
        mode, q_min, q_max, q_num, comb, bins = q_key
        q_array = make_q_array(mode, q_min, q_max, q_num, comb, pixel_bins=bins)
        if len(q_array) < 2:
            raise QArrayError("The q settings give fewer than 2 points.")
        if np.any(np.diff(q_array) <= 0):
            raise QArrayError("The q array is not increasing; check the segment settings.")
        index_map = q_index_map(qmap, q_array)

    sector_key = _sector_key(settings, geometry)
    if previous is not None and previous.sector_key == sector_key:
        sector = previous.sector
    elif settings.sector_on:
        sector = sector_mask(shape, geometry.beam_x, geometry.beam_y,
                             settings.sector_start, settings.sector_end)
        if settings.sector_exclude:
            sector = ~sector
    else:
        sector = None

    return ConversionPlan(
        geometry=geometry, shape=shape, q_map=qmap, correction=correction,
        q_array=q_array, index_map=index_map, sector=sector,
        q_key=q_key, sector_key=sector_key,
    )
