"""Converting images to 1-D profiles and writing ``.dat`` files.

Mirrors qCalibration's ``processMultipleImages``, the path its own comments
call "the suggested version":

* image -> ``azimuthal_average`` with the setup's mask (+ sector), offset,
  limits, correction and q-index maps;
* normalised by the transmitted intensity from the ``.meta`` log or HDF5
  header, scaled by the absolute-intensity coefficient, and q rescaled by
  ``E_image / E_setup``;
* written as tab-separated ``q  I  SE`` with MATLAB's commented header, to an
  ``Averaged`` folder beside the image unless another folder is set.

Differences from MATLAB:

* Multi-frame stacks are converted frame by frame (``name_f0001.dat`` ...).
  MATLAB's ``h5data.data'`` silently assumed one frame.
* Empty q bins are not written (MATLAB wrote zero rows).
* The header records whether the intensities were actually normalised;
  MATLAB's header always claimed so, even when no It was found.
"""

from __future__ import annotations

import datetime as _dt
import os
from dataclasses import dataclass

import numpy as np

from ..io import load_image
from ..model.settings import ConversionSettings
from ..model.session import LoadedImage
from .integrate import (
    ERROR_MODEL_DESCRIPTIONS,
    Profile,
    ScaledProfile,
    azimuthal_average,
    scale_profile,
)
from .metadata import ImageMetadata, find_metadata
from .plan import ConversionPlan

DEFAULT_OUTPUT_SUBFOLDER = "Averaged"


@dataclass
class ConversionResult:
    source_path: str
    frame_index: int
    n_frames: int
    profile: Profile
    scaled: ScaledProfile
    metadata: ImageMetadata
    output_path: str = ""
    #: The absolute-intensity coefficient the scaled intensities include.
    abs_int_coeff: float = 1.0

    @property
    def label(self) -> str:
        name = os.path.basename(self.source_path) or "image"
        if self.n_frames > 1:
            name += f" [{self.frame_index + 1}/{self.n_frames}]"
        return name

    @property
    def normalized(self) -> bool:
        return bool(self.metadata.transmitted and self.metadata.transmitted > 0)


def convert_frame(
    frame: np.ndarray,
    mask: np.ndarray | None,
    plan: ConversionPlan,
    settings: ConversionSettings,
) -> Profile:
    if frame.shape != plan.shape:
        raise ValueError(
            f"image is {frame.shape[1]} × {frame.shape[0]} px but the setup is for "
            f"{plan.shape[1]} × {plan.shape[0]} px"
        )
    return azimuthal_average(
        frame,
        plan.effective_mask(mask),
        plan.correction,
        plan.index_map,
        plan.q_array,
        offset=settings.offset,
        limits=settings.limits,
    )


def convert_loaded(
    image: LoadedImage,
    mask: np.ndarray | None,
    plan: ConversionPlan,
    settings: ConversionSettings,
    setup_energy_kev: float,
    frames: list[int] | None = None,
) -> list[ConversionResult]:
    """Convert some or all frames of an already loaded image."""
    metadata = (
        find_metadata(image.path, image.metadata, settings.meta_mode)
        if image.path else ImageMetadata()
    )
    transmitted = metadata.transmitted if settings.normalize else None
    used = ImageMetadata(**{**metadata.__dict__, "transmitted": transmitted})
    results = []
    for index in (range(image.n_frames) if frames is None else frames):
        profile = convert_frame(image.frame(index), mask, plan, settings)
        scaled = scale_profile(
            profile,
            abs_int_coeff=settings.abs_int_coeff,
            transmitted=transmitted,
            energy_kev=metadata.energy_kev,
            setup_energy_kev=setup_energy_kev,
            error_model=settings.error_model,
            gain=settings.detector_gain,
            read_noise=settings.read_noise,
        )
        results.append(ConversionResult(
            source_path=image.path, frame_index=index, n_frames=image.n_frames,
            profile=profile, scaled=scaled, metadata=used,
            abs_int_coeff=settings.abs_int_coeff,
        ))
    return results


def sort_by_time(paths: list[str]) -> list[str]:
    """Oldest first, by file modification time -- acquisition order.

    Ties (detector files often share a timestamp to the second) break on the
    lower-cased file name, so the order never changes between runs.  Files
    that cannot be stat'ed go last, where their conversion will report why.
    """
    def key(path: str):
        try:
            return (0, os.path.getmtime(path), os.path.basename(path).lower())
        except OSError:
            return (1, 0.0, os.path.basename(path).lower())

    return sorted(paths, key=key)


def output_path_for(source_path: str, settings: ConversionSettings,
                    frame_index: int = 0, n_frames: int = 1) -> str:
    folder = settings.output_folder or os.path.join(
        os.path.dirname(os.path.abspath(source_path)), DEFAULT_OUTPUT_SUBFOLDER
    )
    stem = os.path.splitext(os.path.basename(source_path))[0]
    if n_frames > 1:
        stem += f"_f{frame_index + 1:04d}"
    return os.path.join(folder, stem + ".dat")


def write_dat(path: str, result: ConversionResult, geometry, settings: ConversionSettings) -> None:
    """Write one profile in qCalibration's batch ``.dat`` format."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    meta = result.metadata

    def number(value, fmt):
        return format(value, fmt) if value is not None else "-1"

    lines = [
        f"# Image Filename:  {os.path.basename(result.source_path)}",
        f"# Original Folder: {os.path.dirname(os.path.abspath(result.source_path))}",
    ]
    if result.n_frames > 1:
        lines.append(f"# Frame:  {result.frame_index + 1} of {result.n_frames}")
    lines += [
        f"# Data Processing Time:  {_dt.datetime.now():%d-%b-%Y %H:%M:%S}",
        f"# X-ray Energy (KeV):  {number(meta.energy_kev or geometry.energy_kev, '.4f')}",
        f"# X-ray Wavelength (A):  {geometry.wavelength_a:.4f}",
        f"# X-ray Detector: {geometry.detector}",
        f"# Detector Pixel Size (mm):  {geometry.pixel_size_mm:.4f}",
        f"# Detector Q calibrant: {geometry.calibrant_name}",
        f"# Beam Center :  {geometry.beam_x:.4f}, {geometry.beam_y:.4f}",
        f"# Sample-to-Detector Distance (SDD) (mm):  {geometry.sdd_mm:.3f}",
        f"# Photodiode Value (It):  {number(meta.transmitted, '.4f')}",
        f"# I0 Value:  {number(meta.incident, '.4f')}",
        f"# Exposure Time (s):  {number(meta.exposure_s, '.4f')}",
    ]
    if result.normalized:
        lines.append("# X-ray scattering Intensities are normallized by transmitted flux"
                     "(i.e. Photodiode Value)")
    else:
        lines.append("# X-ray scattering Intensities are NOT normalized: no transmitted "
                     "flux (It) was found or normalization was off")
    if settings.sector_on:
        kind = "excluding" if settings.sector_exclude else "only"
        lines.append(f"# Sector average, {kind} azimuth {settings.sector_start:g} to "
                     f"{settings.sector_end:g} deg (anticlockwise)")
    lines.append(f"# I(q) error model: {settings.error_model} "
                 f"({ERROR_MODEL_DESCRIPTIONS.get(settings.error_model, '')})")
    if settings.error_model == "Poisson + gain":
        lines.append(f"# Detector gain (ADU/photon): {settings.detector_gain:g}; "
                     f"read noise (ADU rms): {settings.read_noise:g}")
    lines += [
        f"# Absolute Intensity was calibrated using: {settings.abs_int_standard}.",
        f"# Scaled by Absolute Intensity Coefficient: {settings.abs_int_coeff:.4f}",
        "# ",
        "# q_(1/A)    I(q)_(cm^-1)     I(q)_SE",
    ]
    scaled = result.scaled
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
        for row in zip(scaled.q, scaled.intensity, scaled.std_error):
            handle.write("\t".join(f"{value:.6e}" for value in row) + "\n")


def convert_file(
    path: str,
    mask: np.ndarray | None,
    plan: ConversionPlan,
    settings: ConversionSettings,
    geometry,
    image_operation=None,
    write: bool = True,
) -> list[ConversionResult]:
    """Load ``path``, convert every frame, and (optionally) write the .dat files."""
    image = load_image(path, operation=image_operation)
    results = convert_loaded(image, mask, plan, settings, geometry.energy_kev)
    if write:
        for result in results:
            result.output_path = output_path_for(path, settings, result.frame_index, result.n_frames)
            write_dat(result.output_path, result, geometry, settings)
    return results


# ---------------------------------------------------------------------------
# Parallel conversion
# ---------------------------------------------------------------------------
#
# Worker *processes*, not threads: the time goes into numpy binning over
# millions of pixels (0.35 s per Eiger 9M image, of which reading is 0.04 s),
# which threads would mostly serialise.  Each worker builds its own maps from
# the geometry and settings once, at start-up -- shipping a 9-megapixel plan
# (~200 MB of maps) to every worker would cost more than recomputing it, and
# build_plan is deterministic, so every worker bins exactly as the GUI would.
# Only the mask (as booleans) is sent.

_WORKER: dict = {}


def _init_worker(geometry, tilt, settings, shape, mask_bits, image_operation) -> None:
    from .plan import build_plan

    _WORKER["plan"] = build_plan(tilt, settings, shape)
    _WORKER["mask"] = None if mask_bits is None else mask_bits.astype(np.float64)
    _WORKER["settings"] = settings
    _WORKER["geometry"] = geometry
    _WORKER["image_operation"] = image_operation


def _convert_in_worker(path: str) -> tuple[list[ConversionResult], float]:
    import time

    started = time.perf_counter()
    results = convert_file(path, _WORKER["mask"], _WORKER["plan"], _WORKER["settings"],
                           _WORKER["geometry"], _WORKER["image_operation"])
    return results, time.perf_counter() - started


def start_workers(count: int, geometry, plan: ConversionPlan, settings: ConversionSettings,
                  mask: np.ndarray | None, image_operation=None):
    """A process pool whose workers are ready to run :func:`convert_in_worker`.

    Use as a context manager; ``pool.submit(convert_in_worker, path)``
    returns a future of ``(results, seconds)``.  Uses the "spawn" start
    method on every platform -- the only one on Windows, and the safe one
    next to a running Qt application elsewhere.
    """
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    mask_bits = None if mask is None else np.asarray(mask) > 0
    return ProcessPoolExecutor(
        max_workers=int(count),
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init_worker,
        initargs=(geometry, plan.geometry, settings, plan.shape, mask_bits, image_operation),
    )


convert_in_worker = _convert_in_worker
