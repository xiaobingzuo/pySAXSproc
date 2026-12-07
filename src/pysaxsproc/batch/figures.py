"""The batch figures, drawn with matplotlib's Agg backend (no pyplot, so they
can be made in a worker thread) and saved as PNG next to the results.

* averaging: all shots with outliers in red | good shots with the average |
  I(low q) against serial2 (radiation damage)
* subtraction: sample, background, subtracted (SAXS, and WAXS when present)
* analysis: Guinier plot | GNOM fit | P(r)
"""

from __future__ import annotations

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from ..oned.curves import Curve
from .atsas import GnomResult, GuinierResult
from .outliers import DamageTrend

DPI = 110


def _save(figure: Figure, path: str) -> str:
    FigureCanvasAgg(figure)
    figure.savefig(path, dpi=DPI)
    return path


def _positive(curve: Curve) -> tuple[np.ndarray, np.ndarray]:
    keep = (curve.intensity > 0) & (curve.q > 0)
    return curve.q[keep], curve.intensity[keep]


def _loglog(ax, title: str) -> None:
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("q (Å⁻¹)")
    ax.set_ylabel("I(q)")
    ax.set_title(title, fontsize=9)
    ax.grid(True, which="both", alpha=0.2)


SEVERE_COLOUR, MINOR_COLOUR = "red", "darkorange"


def averaging_figure(path: str, name: str, shots: list[Curve], serial2: list[int], outliers: list[int],
                     average: Curve | None, damage: DamageTrend | None, severe: list[int] | None = None) -> str:
    """``outliers``: all rejected shots (indices); ``severe``: those from the first pass
    (red), the others are minor (orange).  ``severe=None``: all drawn red."""
    panels = 3 if damage is not None else 2
    figure = Figure(figsize=(4.0 * panels, 3.6), layout="constrained")
    axes = figure.subplots(1, panels)
    bad = set(outliers)
    severe_set = set(outliers if severe is None else severe)
    ax = axes[0]
    for index, shot in enumerate(shots):
        if index not in bad:
            ax.plot(*_positive(shot), lw=0.8)
    for index in outliers:
        is_severe = index in severe_set
        ax.plot(*_positive(shots[index]), "-", color=SEVERE_COLOUR if is_severe else MINOR_COLOUR,
                lw=1.8 if is_severe else 1.4,
                label=f"{'severe' if is_severe else 'minor'} {serial2[index]}")
    n_severe = len(bad & severe_set)
    _loglog(ax, f"{name}: {len(shots)} shots, outliers: {n_severe} severe (red), "
                f"{len(bad) - n_severe} minor (orange)")
    if outliers and len(outliers) <= 10:
        ax.legend(fontsize=7)
    ax = axes[1]
    for index, shot in enumerate(shots):
        if index not in bad:
            ax.plot(*_positive(shot), lw=0.8)
    if average is not None:
        ax.plot(*_positive(average), "-b", lw=2.2, label="average")
        ax.legend(fontsize=7)
    _loglog(ax, "good shots, average in blue" if average is not None else "no good shots")
    if damage is not None:
        ax = axes[2]
        ax.plot(damage.all_serial2, damage.all_level, "o", color="0.6", ms=4, label="all shots")
        ax.plot(damage.serial2, damage.level, "o", color="C0", ms=5, label="good shots")
        minor = [i for i in outliers if i not in severe_set]
        major = [i for i in outliers if i in severe_set]
        for group, colour, label in ((major, SEVERE_COLOUR, "severe outliers"),
                                     (minor, MINOR_COLOUR, "minor outliers")):
            if group:
                ax.plot(damage.all_serial2[group], damage.all_level[group], "x", color=colour, ms=8, mew=2,
                        label=label)
        if damage.slope or damage.slope_err:
            x = damage.serial2
            centre = np.mean(x)
            ax.plot(x, np.mean(damage.level) + damage.slope * (x - centre), "-k", lw=1, label="linear fit")
        ax.set_xlabel("serial2 (shot)")
        ax.set_ylabel("I(low q) / mean")
        ax.set_title(damage.verdict, fontsize=8, wrap=True)
        ax.legend(fontsize=7)
        ax.grid(True, alpha=0.2)
    return _save(figure, path)


def subtraction_figure(path: str, pairs: list[tuple[str, Curve, Curve, Curve]]) -> str:
    """``pairs``: (title, sample, background, subtracted) per detector."""
    figure = Figure(figsize=(4.4 * len(pairs), 3.6), layout="constrained")
    axes = np.atleast_1d(figure.subplots(1, len(pairs)))
    for ax, (title, sample, background, result) in zip(axes, pairs):
        ax.plot(*_positive(sample), "-", color="tab:green", lw=1.2, label="sample")
        ax.plot(*_positive(background), "-", color="tab:blue", lw=1.2, label="background")
        ax.plot(*_positive(result), "-", color="tab:red", lw=1.8, label="subtracted")
        _loglog(ax, title)
        ax.legend(fontsize=7)
    return _save(figure, path)


def analysis_figure(path: str, name: str, curve: Curve, guinier: GuinierResult | None,
                    gnom: GnomResult | None) -> str:
    panels = (guinier is not None) + 2 * (gnom is not None)
    figure = Figure(figsize=(4.0 * max(panels, 1), 3.6), layout="constrained")
    axes = list(np.atleast_1d(figure.subplots(1, max(panels, 1))))
    if guinier is not None:
        ax = axes.pop(0)
        first, last = guinier.first - 1, guinier.last - 1          # autorg counts from 1
        lo = max(int(np.floor(first * 0.9)), 0)
        hi = min(int(np.ceil(last * 1.05)) + 1, len(curve.q))
        q2 = curve.q[lo:hi] ** 2
        intensity, error = curve.intensity[lo:hi], curve.error[lo:hi]
        ok = intensity > 0
        ax.errorbar(q2[ok], intensity[ok], yerr=error[ok], fmt="o", color="tab:red", ms=3, lw=0.8,
                    label="data")
        fit_q2 = curve.q[first:last + 1] ** 2
        ax.plot(fit_q2, guinier.i0 * np.exp(-guinier.rg ** 2 * fit_q2 / 3), "-b", lw=2, label="Guinier fit")
        ax.set_yscale("log")
        ax.set_xlabel("q² (Å⁻²)")
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.ticklabel_format(axis="x", style="sci", scilimits=(0, 0))
        ax.set_ylabel("I(q)")
        ax.set_title(f"{name}: Guinier", fontsize=9)
        rq = curve.q[last] * guinier.rg if last < len(curve.q) else float("nan")
        ax.text(0.04, 0.05, f"Rg = {guinier.rg:.2f} ± {guinier.rg_err:.2f} Å\n"
                f"I(0) = {guinier.i0:.3e}\nq·Rg max = {rq:.2f}\nquality {round(100 * guinier.quality)}%",
                transform=ax.transAxes, fontsize=8, va="bottom")
        ax.legend(fontsize=7)
        ax.grid(True, alpha=0.2)
    if gnom is not None:
        ax = axes.pop(0)
        fit = gnom.fit
        if len(fit):
            ok = fit[:, 1] > 0
            ax.plot(fit[ok, 0], fit[ok, 1], "o", color="tab:blue", ms=2.5, label="data")
            ax.plot(fit[:, 0], fit[:, 3], "-r", lw=1.8, label="GNOM fit")
        _loglog(ax, "GNOM fit")
        ax.legend(fontsize=7)
        ax = axes.pop(0)
        pr = gnom.pr
        ax.errorbar(pr[:, 0], pr[:, 1], yerr=pr[:, 2], fmt="-", color="tab:red", lw=1.8, elinewidth=0.6)
        ax.axhline(0, color="0.5", lw=0.6)
        ax.set_xlabel("r (Å)")
        ax.set_ylabel("P(r)")
        ax.set_title(f"P(r): Dmax = {gnom.dmax:.1f} Å, Rg = {gnom.rg:.2f} Å", fontsize=9)
        ax.grid(True, alpha=0.2)
    return _save(figure, path)
