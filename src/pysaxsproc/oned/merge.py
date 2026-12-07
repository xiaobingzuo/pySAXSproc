"""Merging a SAXS and a WAXS curve -- port of SWAXSmerge.m.

Model, solved by least squares in the overlap window ``q1 <= q <= q2``
(points with I > 0 only, WAXS linearly interpolated onto the SAXS q)::

    alpha * I_WAXS - beta = I_SAXS

alpha (scale) and beta (offset) are both fitted, or either is held at a
given value.  The merged curve is SAXS for ``q <= q1`` and the scaled WAXS
``alpha * I - beta`` for ``q > q1``, with the WAXS error propagated
including the fit uncertainty::

    var = (alpha * err)^2 + I^2 Var(alpha) - 2 I Cov(alpha, beta) + Var(beta)

Default window: q1 = lowest WAXS q with I > 0, q2 = highest SAXS q with
I > 0 (SWAXSmerge's setDefaultQRange).  Output names follow SWAXSmerge:
``SW<rest of the SAXS name>.dat`` in ``SWAXS/Merged``, with one line per
merge appended to ``SWAXS_merging.txt`` there.
"""

from __future__ import annotations

import datetime as _dt
import os
from dataclasses import dataclass

import numpy as np

from .curves import Curve, write_curve


class MergeError(ValueError):
    pass


@dataclass
class MergeFit:
    alpha: float
    beta: float
    covariance: np.ndarray    # 2 x 2: [Var a, Cov ab; Cov ab, Var b]
    points: int


def default_q_range(saxs: Curve, waxs: Curve) -> tuple[float, float]:
    q1 = waxs.q[waxs.intensity > 0].min() if np.any(waxs.intensity > 0) else 0.84
    q2 = saxs.q[saxs.intensity > 0].max() if np.any(saxs.intensity > 0) else 0.88
    return float(q1), float(q2)


def fit_merge(saxs: Curve, waxs: Curve, q1: float, q2: float,
              fix_alpha: bool = False, fix_beta: bool = False,
              alpha: float = 1.0, beta: float = 0.0) -> MergeFit:
    """Fit alpha and/or beta.  Raises :class:`MergeError` with a reason."""
    if fix_alpha and fix_beta:
        return MergeFit(alpha, beta, np.zeros((2, 2)), 0)
    if not q1 < q2:
        raise MergeError("q1 must be smaller than q2.")
    in_s = (saxs.q >= q1) & (saxs.q <= q2) & (saxs.intensity > 0)
    in_w = (waxs.q >= q1) & (waxs.q <= q2) & (waxs.intensity > 0)
    if in_s.sum() < 3 or in_w.sum() < 3:
        raise MergeError("Fewer than 3 points of each curve in the q1–q2 overlap; widen it.")
    q_s, i_s = saxs.q[in_s], saxs.intensity[in_s]
    order = np.argsort(waxs.q[in_w])
    q_w, i_w = waxs.q[in_w][order], waxs.intensity[in_w][order]
    # Linear interpolation with linear extrapolation at the ends (interp1 'extrap').
    i_wi = np.interp(q_s, q_w, i_w)
    for end, sel in ((0, q_s < q_w[0]), (-1, q_s > q_w[-1])):
        if sel.any():
            a, b = (0, 1) if end == 0 else (-2, -1)
            slope = (i_w[b] - i_w[a]) / (q_w[b] - q_w[a])
            i_wi[sel] = i_w[end] + slope * (q_s[sel] - q_w[end])
    valid = np.isfinite(i_wi) & (i_wi > 0)
    n = int(valid.sum())
    if n < 3:
        raise MergeError("Not enough valid overlap points.")
    iw, isx = i_wi[valid], i_s[valid]
    cov = np.zeros((2, 2))
    if fix_alpha:
        residual = alpha * iw - isx
        beta = float(residual.mean())
        sigma2 = np.sum((residual - beta) ** 2) / max(n - 1, 1)
        cov[1, 1] = sigma2 / n
    elif fix_beta:
        alpha = float(iw @ (isx + beta) / (iw @ iw))
        residual = iw * alpha - (isx + beta)
        sigma2 = np.sum(residual ** 2) / max(n - 1, 1)
        cov[0, 0] = sigma2 / (iw @ iw)
    else:
        design = np.column_stack([iw, -np.ones(n)])
        params, *_ = np.linalg.lstsq(design, isx, rcond=None)
        alpha, beta = float(params[0]), float(params[1])
        residual = design @ params - isx
        sigma2 = np.sum(residual ** 2) / max(n - 2, 1)
        cov = sigma2 * np.linalg.inv(design.T @ design)
    return MergeFit(float(alpha), float(beta), cov, n)


def build_merged(saxs: Curve, waxs: Curve, q1: float, fit: MergeFit, name: str = "") -> Curve:
    low = saxs.q <= q1
    high = waxs.q > q1
    i_w, e_w = waxs.intensity[high], waxs.error[high]
    cov = fit.covariance
    variance = (fit.alpha * e_w) ** 2 + i_w ** 2 * cov[0, 0] - 2 * i_w * cov[0, 1] + cov[1, 1]
    q = np.concatenate([saxs.q[low], waxs.q[high]])
    intensity = np.concatenate([saxs.intensity[low], fit.alpha * i_w - fit.beta])
    error = np.concatenate([saxs.error[low], np.sqrt(np.maximum(variance, 0))])
    order = np.argsort(q, kind="stable")
    data = np.column_stack([q, intensity, error])[order]
    data = data[np.all(np.isfinite(data), axis=1)]
    return Curve(q=data[:, 0], intensity=data[:, 1], error=data[:, 2], name=name)


def merged_name(saxs_name: str) -> str:
    """``SW`` + the SAXS name without its leading ``S`` (SWAXSmerge)."""
    body = saxs_name[1:] if saxs_name[:1].upper() == "S" else saxs_name
    return "SW" + body


def write_merged(path: str, merged: Curve, saxs_name: str, waxs_name: str,
                 fit: MergeFit, q1: float, q2: float) -> None:
    write_curve(path, merged, [
        "Merged SAXS/WAXS data",
        f"SAXS file  : {saxs_name}",
        f"WAXS file  : {waxs_name}",
        f"Alpha (WAXS scale factor) : {fit.alpha:.6f}",
        f"Beta  (WAXS background)   : {fit.beta:.6f}",
        f"Merge q range : q1={q1:.4f}  q2={q2:.4f}  (A^-1)",
        f"Created : {_dt.datetime.now():%Y-%m-%d %H:%M:%S}",
    ])


def append_merge_log(folder: str, saxs_name: str, waxs_name: str, fit: MergeFit,
                     q1: float, q2: float) -> str:
    """One record per merge in ``SWAXS_merging.txt`` (SWAXSmerge's appendMergeLog)."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "SWAXS_merging.txt")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        if new:
            handle.write("% SAXS_file\tWAXS_file\talpha\tbeta\tq1(A^-1)\tq2(A^-1)\tDate\n")
        handle.write(f"{saxs_name}\t{waxs_name}\t{fit.alpha:.6f}\t{fit.beta:.6f}\t"
                     f"{q1:.4f}\t{q2:.4f}\t{_dt.datetime.now():%Y-%m-%d %H:%M:%S}\n")
    return path
