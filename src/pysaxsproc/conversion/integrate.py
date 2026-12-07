"""Azimuthal averaging -- port of ``circularavgnew2c.c``.

For every q bin ``k`` over the valid pixels ``i`` in it (``n`` of them)::

    mean_k  = Σ (raw_i − offset) / n
    corr_k  = Σ qCMap_i / n × 1e-6
    I_k     = mean_k × corr_k
    SE_k    = sqrt((Σ (raw_i − offset)² / n − mean_k²) / n) × corr_k
    alt_k   = sqrt(Σ (raw_i − offset)) / n × corr_k

Note the correction is **averaged per bin and then multiplied**, not applied
pixel by pixel -- that is what the C code does, and absolute-intensity
coefficients in existing setup files were calibrated that way.

A pixel is valid when ``mask > 0`` and ``low < raw < high`` (raw counts,
*before* the offset is subtracted -- also as in the C code), and, unlike
MATLAB, when it falls inside the q range (see :func:`.maps.q_index_map`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

#: The C code's scale on the averaged correction.
CORRECTION_SCALE = 1e-6

#: qCalibration's batch path multiplies by this again when writing .dat
#: files (``data(:,2)*absIntCoeff/phd*1e-6``).  Kept so that existing
#: absolute-intensity coefficients give the same cm⁻¹ values.
OUTPUT_SCALE = 1e-6


@dataclass
class Profile:
    """The six columns of ``circularavgnew2c``'s output, one row per q bin."""

    q: np.ndarray
    intensity: np.ndarray       # column 2
    std_error: np.ndarray       # column 3, standard error of the mean
    poisson_error: np.ndarray   # column 4, sqrt(Σ counts)/N, corrected
    pixels: np.ndarray          # column 5
    correction: np.ndarray      # column 6, mean correction × 1e-6
    #: Σ raw counts per bin (before the offset) -- what photon noise depends
    #: on.  Not one of the C columns; used by the Poisson error model.
    raw_sum: np.ndarray | None = None
    #: Σ (raw − offset) per bin -- the signal above the dark level, used by
    #: the gain-corrected Poisson model.
    signal_sum: np.ndarray | None = None

    @property
    def filled(self) -> np.ndarray:
        """Bins that received at least one pixel."""
        return self.pixels > 0

    def as_matrix(self) -> np.ndarray:
        return np.column_stack(
            [self.q, self.intensity, self.std_error, self.poisson_error,
             self.pixels, self.correction]
        )


def valid_pixels(
    image: np.ndarray,
    mask: np.ndarray | None,
    limits: tuple[float, float],
) -> np.ndarray:
    """``mask > 0`` and strictly inside the count limits, as in the C code."""
    low, high = sorted(limits)
    valid = (image > low) & (image < high) & np.isfinite(image)
    if mask is not None:
        valid &= mask > 0
    return valid


def azimuthal_average(
    image: np.ndarray,
    mask: np.ndarray | None,
    correction: np.ndarray,
    index_map: np.ndarray,
    q_array: np.ndarray,
    offset: float = 0.0,
    limits: tuple[float, float] = (-1.0, 1e6),
) -> Profile:
    """Average ``image`` into the bins of ``q_array``.  All arrays share a shape."""
    shapes = {image.shape, correction.shape, index_map.shape}
    if mask is not None:
        shapes.add(mask.shape)
    if len(shapes) != 1:
        raise ValueError(f"image, mask and maps differ in shape: {sorted(shapes)}")

    n_bins = len(q_array)
    valid = valid_pixels(image, mask, limits) & (index_map >= 0)
    bins = index_map[valid].astype(np.intp)
    counts = np.asarray(image, dtype=float)[valid] - offset

    pixels = np.bincount(bins, minlength=n_bins).astype(float)
    total = np.bincount(bins, weights=counts, minlength=n_bins)
    total_sq = np.bincount(bins, weights=counts * counts, minlength=n_bins)
    total_corr = np.bincount(bins, weights=correction[valid], minlength=n_bins)
    raw_sum = total + offset * pixels

    with np.errstate(divide="ignore", invalid="ignore"):
        mean = np.where(pixels > 0, total / pixels, 0.0)
        corr = np.where(pixels > 0, total_corr / pixels * CORRECTION_SCALE, 0.0)
        variance = np.maximum(total_sq / pixels - mean * mean, 0.0)
        std_error = np.where(pixels > 0, np.sqrt(variance / pixels) * corr, 0.0)
        # sqrt of a negative sum (offset larger than the counts) is NaN in C
        # too; it only affects this secondary error column.
        poisson = np.where(pixels > 0, np.sqrt(total) / pixels * corr, 0.0)

    return Profile(
        q=np.asarray(q_array, dtype=float).copy(),
        intensity=mean * corr,
        std_error=std_error,
        poisson_error=poisson,
        raw_sum=raw_sum,
        signal_sum=total,
        pixels=pixels,
        correction=corr,
    )


#: Error models for I(q), as offered in the 2D → 1D tab.
ERROR_MODELS: tuple[str, ...] = ("SEM", "Poisson", "Poisson + gain")

ERROR_MODEL_DESCRIPTIONS: dict[str, str] = {
    "SEM": "standard error of the mean: std of the pixels in the q bin / sqrt(N)",
    "Poisson": "Poisson: sqrt(sum of raw counts in the q bin) / N",
    "Poisson + gain": "gain-corrected Poisson: sqrt(gain * sum(raw - offset) "
                      "+ N * read_noise^2) / N, values in detector units",
}


def intensity_error(profile: Profile, model: str = "SEM", gain: float = 1.0,
                    read_noise: float = 0.0) -> np.ndarray:
    """The error of I(q) per bin, before normalisation, for an error model.

    * ``SEM`` -- standard error of the mean from the pixel scatter in each
      bin (``circularavgnew2c`` column 3; qCalibration's batch output).
      Makes no assumption about the detector, so it suits integrating
      detectors (CCD, flat panel), but it also counts real variation inside
      a bin -- a steep slope across a wide bin, or anisotropy -- as noise.
    * ``Poisson`` -- photon-counting noise: ``sqrt(Σ raw) / N``, scaled like
      I.  Right for Pilatus / Eiger raw counts, and unaffected by slopes or
      anisotropy; wrong for detectors whose values are not photon counts.
      Uses the *raw* counts: on a photon-counting detector every count is a
      photon, and subtracting a constant offset afterwards does not remove
      their noise.  (A noiseless electronic pedestal only exists on
      integrating detectors, where this model does not apply -- use SEM.)
      ``circularavgnew2c``'s own column 4 uses raw − offset; that column is
      kept unchanged in :class:`Profile` for comparison with the C code.  The
      two agree whenever the offset is 0, the usual case for Pilatus/Eiger.
    * ``Poisson + gain`` -- for integrating detectors (CCD, flat panel, image
      plate), whose values are detector units (ADU), not photons.  With the
      offset as the dark level (a noiseless pedestal), a pixel's variance is
      ``gain · (raw − offset) + read_noise²`` (ADU²), so the error of the bin
      mean is ``sqrt(gain · Σ(raw − offset) + N · read_noise²) / N``, scaled
      like I.  ``gain`` is in ADU per photon, ``read_noise`` in ADU rms; see
      the README for how to measure them.  With gain 1 and read noise 0 this
      is exactly ``circularavgnew2c``'s column 4.
    """
    if model == "SEM":
        return profile.std_error
    if model == "Poisson":
        if profile.raw_sum is None:
            return profile.poisson_error
        with np.errstate(divide="ignore", invalid="ignore"):
            error = np.sqrt(np.clip(profile.raw_sum, 0, None)) / profile.pixels * profile.correction
        return np.where(profile.pixels > 0, error, 0.0)
    if model == "Poisson + gain":
        signal = profile.signal_sum
        if signal is None:
            raise ValueError("this profile has no signal sum; recompute it")
        variance = gain * np.clip(signal, 0, None) + profile.pixels * read_noise ** 2
        with np.errstate(divide="ignore", invalid="ignore"):
            error = np.sqrt(variance) / profile.pixels * profile.correction
        return np.where(profile.pixels > 0, error, 0.0)
    raise ValueError(f"unknown error model {model!r}; choose from {ERROR_MODELS}")


@dataclass
class ScaledProfile:
    """What goes into a .dat file: q, I and its standard error."""

    q: np.ndarray
    intensity: np.ndarray
    std_error: np.ndarray  # the error of I under the chosen error model
    factor: float          # absIntCoeff / It × OUTPUT_SCALE
    q_scale: float         # energy / setup energy


def scale_profile(
    profile: Profile,
    abs_int_coeff: float = 1.0,
    transmitted: float | None = None,
    energy_kev: float | None = None,
    setup_energy_kev: float | None = None,
    drop_empty: bool = True,
    error_model: str = "SEM",
    gain: float = 1.0,
    read_noise: float = 0.0,
) -> ScaledProfile:
    """Apply the batch-mode normalisation of ``processMultipleImages``.

    ``I × absIntCoeff / It × 1e-6``; ``q × E / E_setup`` when the image's own
    energy is known (corrects shot-to-shot energy drift).  A missing or
    non-positive ``It`` means "not normalised" (MATLAB sets ``phd = 1``).

    ``drop_empty`` leaves out bins with no pixels.  MATLAB wrote them as
    zero-intensity rows, which break log plots and fits downstream.
    """
    it = transmitted if transmitted and transmitted > 0 else 1.0
    factor = abs_int_coeff / it * OUTPUT_SCALE
    q_scale = 1.0
    if energy_kev and setup_energy_kev and energy_kev > 0 and setup_energy_kev > 0:
        q_scale = energy_kev / setup_energy_kev
    keep = profile.filled if drop_empty else np.ones(len(profile.q), dtype=bool)
    error = intensity_error(profile, error_model, gain, read_noise)
    return ScaledProfile(
        q=profile.q[keep] * q_scale,
        intensity=profile.intensity[keep] * factor,
        std_error=error[keep] * factor,
        factor=factor,
        q_scale=q_scale,
    )
