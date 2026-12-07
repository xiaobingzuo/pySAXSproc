"""Background subtraction of 1-D curves (Phase 5).

    I_sub(q) = I_sample(q) - alpha * I_background(q) - beta

alpha is usually close to 1 and beta close to 0.  The background is used on
the sample's q points: when its q grid differs it is linearly interpolated,
and the result covers only the q range both curves share (no
extrapolation).  Errors add in quadrature::

    err_sub = sqrt(err_sample^2 + (alpha * err_background)^2)

(alpha and beta are treated as exact -- they are chosen, not fitted.)

Output: ``<sample name>_bsub.dat``, by default beside the sample file, with
the parent files, alpha and beta in the header.
"""

from __future__ import annotations

import datetime as _dt
import os

import numpy as np

from .curves import Curve, write_curve
from .logfile import strip_data_extension


def background_on_sample_q(sample: Curve, background: Curve) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(mask over the sample's q, background I, background err) on those q.

    Identical q grids (the normal case) are used as they are; otherwise the
    background is interpolated and sample points outside its q range are
    masked out.
    """
    if len(sample.q) == len(background.q) and np.allclose(sample.q, background.q, rtol=1e-6, atol=0):
        return np.ones(len(sample.q), dtype=bool), background.intensity, background.error
    order = np.argsort(background.q)
    bq = background.q[order]
    inside = (sample.q >= bq[0]) & (sample.q <= bq[-1])
    intensity = np.interp(sample.q[inside], bq, background.intensity[order])
    error = np.interp(sample.q[inside], bq, background.error[order])
    return inside, intensity, error


def subtract(sample: Curve, background: Curve, alpha: float = 1.0, beta: float = 0.0,
             name: str | None = None) -> Curve:
    """``sample - alpha * background - beta`` on the sample's q points."""
    inside, bg_i, bg_e = background_on_sample_q(sample, background)
    if not inside.any():
        raise ValueError(f"{background.name} does not cover any q of {sample.name}")
    intensity = sample.intensity[inside] - alpha * bg_i - beta
    error = np.sqrt(sample.error[inside] ** 2 + (alpha * bg_e) ** 2)
    return Curve(q=sample.q[inside], intensity=intensity, error=error,
                 name=name if name is not None else bsub_name(sample.name))


def scaled_background(sample: Curve, background: Curve, alpha: float, beta: float) -> Curve:
    """``alpha * background + beta`` -- exactly what is subtracted -- on the
    sample's q, for comparing with the sample."""
    inside, bg_i, bg_e = background_on_sample_q(sample, background)
    return Curve(q=sample.q[inside], intensity=alpha * bg_i + beta, error=alpha * bg_e,
                 name=f"{background.name} × {alpha:g}" + (f" + {beta:g}" if beta else ""))


def bsub_name(sample_name: str) -> str:
    """``<sample>_bsub`` (no extension)."""
    return strip_data_extension(os.path.basename(sample_name)) + "_bsub"


def bsub_path(sample_path: str, folder: str = "") -> str:
    """Output path: ``<folder or sample's folder>/<sample>_bsub.dat``."""
    folder = folder or os.path.dirname(os.path.abspath(sample_path))
    return os.path.join(folder, bsub_name(sample_path) + ".dat")


def write_bsub(path: str, result: Curve, sample_path: str, background_path: str,
               alpha: float, beta: float) -> None:
    write_curve(path, result, [
        "Background-subtracted data: I_sub = I_sample - alpha * I_background - beta",
        f"Sample file : {os.path.abspath(sample_path)}",
        f"Background file : {os.path.abspath(background_path)}",
        f"alpha : {alpha:.6f}",
        f"beta : {beta:.6g}",
        "Error : sqrt(err_sample^2 + (alpha * err_background)^2)",
        f"Created : {_dt.datetime.now():%Y-%m-%d %H:%M:%S}",
    ])
