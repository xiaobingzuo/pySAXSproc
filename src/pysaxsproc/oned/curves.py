"""1-D curves: reading, averaging and writing.

Averaging is SAXSLee's ``SAXSLee_mrgker.m``::

    I_avg   = mean(I_i)
    err_avg = sqrt(sum(err_i^2)) / N

on the q points of the first curve.  SAXS and WAXS curves are averaged
separately (``SAXSLee_scanmerge_old``), and the result's name is the common
part of the shot names up to the last underscore -- ``S<sample>_<serial1>``
-- with ``.avg`` (written to ``Processed``).  The header carries the mean
of the shots' It / I0 / energy / exposure from their ``Log/L*.meta`` files,
as SAXSLee did.

One departure: SAXSLee assumed every curve had the first curve's q points.
Here curves on a different q grid are interpolated onto it (and the result
says so); identical grids -- the normal case -- are used as they are.
"""

from __future__ import annotations

import datetime as _dt
import os
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Curve:
    q: np.ndarray
    intensity: np.ndarray
    error: np.ndarray
    name: str = ""
    path: str = ""
    header: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.q)


def read_curve(path: str) -> Curve:
    """Read ``q  I  [err ...]`` text data, skipping ``%`` / ``#`` / text lines.

    Two-column files get ``err = sqrt(|I|)`` (SAXSLee_loaddata); columns past
    the third are ignored; all-zero rows (padding) are dropped (SWAXSmerge's
    readDatFile).  ``% key : value`` header lines are kept in ``header``.
    """
    rows: list[list[float]] = []
    header: dict[str, str] = {}
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                continue
            if line[0] in "%#":
                text = line.lstrip("%#").strip()
                if ":" in text:
                    key, _, value = text.partition(":")
                    header[key.strip()] = value.strip()
                continue
            try:
                values = [float(v) for v in line.replace(",", " ").split()]
            except ValueError:
                continue
            if len(values) >= 2:
                rows.append(values[:3] if len(values) >= 3 else values[:2] + [np.nan])
    if not rows:
        raise ValueError(f"{os.path.basename(path)}: no data rows")
    data = np.array(rows, dtype=float)
    data = data[np.any(data[:, :2] != 0, axis=1)]
    error = data[:, 2]
    missing = np.isnan(error)
    error[missing] = np.sqrt(np.abs(data[missing, 1]))
    return Curve(q=data[:, 0], intensity=data[:, 1], error=error,
                 name=os.path.splitext(os.path.basename(path))[0], path=path, header=header)


def common_name(names: list[str]) -> str:
    """SAXSLee's averaged-file name: the shared leading part, cut at the last
    underscore (or space, or dot) of the first name inside it."""
    if not names:
        return "average"
    prefix = os.path.commonprefix(list(names))
    if len(names) == 1:
        prefix = names[0]
    for separator in (" ", "_", "."):
        cut = prefix.rfind(separator)
        if cut > 0 and (len(names) > 1 or separator == "_"):
            return prefix[:cut].replace(" ", "_")
    return prefix.replace(" ", "_") or "average"


@dataclass
class Average:
    curve: Curve
    sources: list[str]
    interpolated: bool = False


def average_curves(curves: list[Curve], name: str | None = None) -> Average:
    """Mean of the curves; error sqrt(sum err^2)/N (SAXSLee_mrgker)."""
    if not curves:
        raise ValueError("nothing to average")
    q = curves[0].q
    interpolated = False
    intensities, variances = [], []
    for curve in curves:
        if len(curve.q) == len(q) and np.allclose(curve.q, q, rtol=1e-6, atol=0):
            intensities.append(curve.intensity)
            variances.append(curve.error ** 2)
        else:
            interpolated = True
            order = np.argsort(curve.q)
            intensities.append(np.interp(q, curve.q[order], curve.intensity[order],
                                         left=np.nan, right=np.nan))
            variances.append(np.interp(q, curve.q[order], curve.error[order] ** 2,
                                       left=np.nan, right=np.nan))
    intensity = np.nanmean(np.vstack(intensities), axis=0)
    error = np.sqrt(np.nansum(np.vstack(variances), axis=0)) / len(curves)
    keep = np.isfinite(intensity)
    sources = [curve.name for curve in curves]
    curve = Curve(q=q[keep], intensity=intensity[keep], error=error[keep],
                  name=name or common_name(sources))
    return Average(curve=curve, sources=sources, interpolated=interpolated)


def mean_metadata(metas: list) -> dict[str, float]:
    """Mean It / I0 / energy / exposure over shots (SAXSLee averages ``phd``,
    ``ic``, ``energy``, ``exposuretime``); missing values are left out."""
    fields = (("phd", "transmitted"), ("ic", "incident"),
              ("energy", "energy_kev"), ("exposuretime", "exposure_s"))
    result = {}
    for label, attribute in fields:
        values = [getattr(m, attribute) for m in metas
                  if m is not None and getattr(m, attribute) is not None]
        if values:
            result[label] = float(np.mean(values))
    return result


def write_curve(path: str, curve: Curve, header_lines: list[str]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for line in header_lines:
            handle.write(f"% {line}\n")
        handle.write("% \n% q(A^-1)   I(q)   I(q)_err\n")
        for row in zip(curve.q, curve.intensity, curve.error):
            handle.write("\t".join(f"{v:.8e}" for v in row) + "\n")


def write_average(path: str, average: Average, metadata: dict[str, float] | None = None) -> None:
    """``.avg`` file in SAXSLee's layout: metadata, file list, date, then q I err."""
    lines = [f"{key} : {value:0.3f}" for key, value in (metadata or {}).items()]
    lines.append("Filename : " + "".join(f" {s};" for s in average.sources))
    lines.append(f"Date & Time : {_dt.datetime.now():%d-%b-%Y %H:%M:%S}")
    lines.append(f"Averaged {len(average.sources)} curve(s): mean I, error sqrt(sum err^2)/N")
    if average.interpolated:
        lines.append("Some curves had different q points and were interpolated "
                     "onto the first curve's q")
    write_curve(path, average.curve, lines)
