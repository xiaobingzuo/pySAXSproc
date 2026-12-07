"""Batch processing of a SAXS/WAXS series (Phase 6; bioSAXSmatV4 "Avg by serials").

For each serial1 of the sequence, in the given order:

1. find its shots ``S<sample>_<serial1>_<serial2>`` in the SAXS folder (and
   ``W…`` in the WAXS folder);
2. find outlier shots (:mod:`.outliers`) and the I(low q) trend against
   serial2 (radiation damage); WAXS uses the SAXS outliers by default (they
   are the same exposures), or its own test;
3. average the good shots -> ``Processed/S<sample>_<serial1>.avg`` (and W…);
4. a name containing "buf" or "bkg" makes it the background for every
   following serial, until the next background; any other serial is a
   sample and gets ``I - 1.0 · I_bg`` -> ``…_bsub.dat`` (SAXS and WAXS);
5. SAXS samples only: Guinier (ATSAS autorg) and P(r) (ATSAS datgnom over
   q_min = autorg's first Guinier point to q_max = 0.35 Å⁻¹ by default ->
   ``…_bsub.out`` and ``…_bsub_pr.dat``).

Figures are PNGs in the Processed folder; ``Auto_Avg.log`` and
``Auto_result.log`` are appended to (as in MATLAB); a summary table is written
to ``<report>_summary.csv`` and the report to a Word file (:mod:`.report`).

Qt-free: the tab runs :func:`run_batch` in a worker thread and passes
callbacks for progress, messages and each finished serial.
"""

from __future__ import annotations

import csv
import datetime as _dt
import os
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..oned.curves import Curve, average_curves, read_curve, write_curve
from ..oned.subtract import subtract, write_bsub
from . import figures
from .atsas import PDDF_Q_MAX, AtsasError, GnomResult, GuinierResult, last_point, run_autorg, run_datgnom, write_pr
from .outliers import DamageTrend, OutlierParams, OutlierResult, damage_trend, find_outliers
from .serials import SerialGroup, index_folder, is_background, parse_serials

DEFAULT_REPORT = "myReport.doc"


@dataclass
class BatchSettings:
    saxs_dir: str
    waxs_dir: str
    processed_dir: str
    serials: str
    process_waxs: bool = True
    outliers: OutlierParams = field(default_factory=OutlierParams)
    waxs_own_outliers: bool = False
    check_damage: bool = True
    guinier: bool = True
    pddf: bool = True
    pddf_q_max: float = PDDF_Q_MAX      # Å⁻¹; q_min comes from autorg
    atsas_bin: str = ""
    report_name: str = DEFAULT_REPORT
    alpha: float = 1.0
    beta: float = 0.0

    @classmethod
    def defaults(cls, root: str, serials: str = "") -> "BatchSettings":
        return cls(saxs_dir=os.path.join(root, "SAXS", "Averaged"),
                   waxs_dir=os.path.join(root, "WAXS", "Averaged"),
                   processed_dir=os.path.join(root, "Processed"), serials=serials)


@dataclass
class DetectorResult:
    group: SerialGroup
    serial2: list[int]
    outliers: list[int]                 # serial2 numbers of the rejected shots (both passes)
    severe: list[int] = field(default_factory=list)   # serial2 numbers, first pass
    average: Curve | None = None
    avg_path: str = ""
    bsub: Curve | None = None
    bsub_path: str = ""
    note: str = ""

    @property
    def n_shots(self) -> int:
        return len(self.serial2)

    @property
    def minor(self) -> list[int]:
        return [s for s in self.outliers if s not in set(self.severe)]


@dataclass
class SerialResult:
    serial1: int
    name: str = ""
    role: str = ""                       # "background", "sample" or "" (failed)
    saxs: DetectorResult | None = None
    waxs: DetectorResult | None = None
    background: str = ""                 # name of the background used
    damage: DamageTrend | None = None
    guinier: GuinierResult | None = None
    gnom: GnomResult | None = None
    figures: list[tuple[str, str]] = field(default_factory=list)   # (caption, png path)
    messages: list[tuple[str, str]] = field(default_factory=list)  # (level, text)

    def say(self, level: str, text: str) -> None:
        self.messages.append((level, text))


@dataclass
class BatchRun:
    settings: BatchSettings
    order: list[int]
    results: list[SerialResult] = field(default_factory=list)
    started: _dt.datetime = field(default_factory=_dt.datetime.now)
    report_path: str = ""
    report_note: str = ""             # created / appended / why it went to another file
    summary_path: str = ""
    stopped: bool = False


@dataclass
class _Background:
    name: str
    saxs: Curve
    saxs_path: str
    waxs: Curve | None
    waxs_path: str


def _read(group: SerialGroup, result: SerialResult) -> tuple[list[Curve], list[int]]:
    curves, serial2 = [], []
    for shot in group.shots:
        try:
            curves.append(read_curve(shot.path))
            serial2.append(shot.serial2)
        except (OSError, ValueError) as exc:
            result.say("warn", f"cannot read {os.path.basename(shot.path)}: {exc}")
    return curves, serial2


def _average(group: SerialGroup, curves: list[Curve], serial2: list[int], bad: list[int],
             processed: str, describe: str, result: SerialResult,
             severe: list[int] | None = None) -> DetectorResult:
    detector = DetectorResult(group, serial2, [serial2[i] for i in bad],
                              [serial2[i] for i in (bad if severe is None else severe)])
    good = [i for i in range(len(curves)) if i not in set(bad)]
    if not good:
        detector.note = "all shots rejected: nothing averaged"
        result.say("error", f"{group.name}: every shot is an outlier -- measurement needs to be redone")
        return detector
    average = average_curves([curves[i] for i in good], name=group.name).curve
    path = os.path.join(processed, group.name + ".avg")
    write_curve(path, average, [
        f"File name with serial # : {group.name}. Total {len(curves)} scans.",
        "Outliers scan # : " + (" ".join(str(s) for s in detector.outliers) or "none"),
        "Severe outliers (pass 1) : " + (" ".join(str(s) for s in detector.severe) or "none")
        + ";  minor outliers (pass 2) : " + (" ".join(str(s) for s in detector.minor) or "none"),
        f"Outlier test : {describe}",
        "Filename : " + "".join(f" {os.path.basename(curves[i].path)};" for i in good),
        f"Averaged {len(good)} curve(s): mean I, error sqrt(sum err^2)/N",
        f"Date & Time : {_dt.datetime.now():%d-%b-%Y %H:%M:%S}",
    ])
    detector.average, detector.avg_path = average, path
    return detector


def _clean(curve: Curve) -> Curve:
    """Drop points with no error estimate (masked bins) before ATSAS sees them."""
    keep = np.isfinite(curve.intensity) & np.isfinite(curve.error) & (curve.error > 0)
    return Curve(curve.q[keep], curve.intensity[keep], curve.error[keep], curve.name)


def _subtract(detector: DetectorResult, background: Curve, background_path: str,
              settings: BatchSettings, result: SerialResult) -> None:
    try:
        bsub = _clean(subtract(detector.average, background, settings.alpha, settings.beta))
    except ValueError as exc:
        result.say("error", f"{detector.group.name}: subtraction failed: {exc}")
        return
    path = os.path.join(settings.processed_dir, detector.group.name + "_bsub.dat")
    write_bsub(path, bsub, detector.avg_path, background_path, settings.alpha, settings.beta)
    detector.bsub, detector.bsub_path = bsub, path


def process_serial(serial1: int, saxs_index: dict, waxs_index: dict, settings: BatchSettings,
                   background: _Background | None) -> tuple[list[SerialResult], _Background | None]:
    """All groups of one serial1 (normally one); returns the background now in force."""
    groups = saxs_index.get(serial1, [])
    if not groups:
        failed = SerialResult(serial1, name=f"serial {serial1}")
        failed.say("error", f"serial {serial1}: no SAXS files in {settings.saxs_dir}")
        return [failed], background
    results = []
    for group in groups:
        result = SerialResult(serial1, name=group.name)
        results.append(result)
        if len(groups) > 1:
            result.say("warn", f"serial {serial1} is used by {len(groups)} sample names; "
                               "each is processed separately")
        background = _process_group(group, waxs_index, settings, background, result)
    return results, background


def _process_group(group: SerialGroup, waxs_index: dict, settings: BatchSettings,
                   background: _Background | None, result: SerialResult) -> _Background | None:
    processed = settings.processed_dir
    params = settings.outliers
    curves, serial2 = _read(group, result)
    if not curves:
        result.say("error", f"{group.name}: no readable shots")
        return background
    outlier_result: OutlierResult = find_outliers(curves, params)
    if outlier_result.note:
        result.say("warn", f"{group.name}: {outlier_result.note}")
    bad = outlier_result.outliers
    saxs = _average(group, curves, serial2, bad, processed, params.describe(), result,
                    outlier_result.severe)
    result.saxs = saxs
    good = outlier_result.good(len(curves))
    if settings.check_damage and len(curves) >= 3:
        result.damage = damage_trend(curves, serial2, good, params.q1)
    result.figures.append(("Averaging: all shots (severe outliers red, minor orange), good shots with "
                           "the average" + (", I(low q) against serial2" if result.damage else ""),
                           figures.averaging_figure(os.path.join(processed, group.name + "_avg.png"),
                                                    group.name, curves, serial2, bad, saxs.average,
                                                    result.damage, outlier_result.severe)))
    fraction = len(bad) / len(curves)
    level = "warn" if fraction > 1 / 3 else "ok"
    result.say(level, f"{group.name}: {len(curves)} shots, {len(bad)} outlier(s)"
               + (f" -- severe: {' '.join(map(str, saxs.severe)) or 'none'}; "
                  f"minor: {' '.join(map(str, saxs.minor)) or 'none'}" if bad else "")
               + ("  -- more than 1/3 are outliers, check the data!" if fraction > 1 / 3 else ""))
    if result.damage is not None and result.damage.severity:
        result.say("warn" if result.damage.severity < 3 else "error", f"{group.name}: {result.damage.verdict}")

    # -- WAXS ---------------------------------------------------------------
    if settings.process_waxs:
        candidates = [g for g in waxs_index.get(group.serial1, []) if g.sample == group.sample] \
            or waxs_index.get(group.serial1, [])
        if not candidates:
            result.say("warn", f"{group.name}: no WAXS files for serial {group.serial1}")
        else:
            wgroup = candidates[0]
            wcurves, wserial2 = _read(wgroup, result)
            if wcurves:
                if settings.waxs_own_outliers:
                    wparams = OutlierParams(**{**params.__dict__, "q1": 0.0, "q2": np.inf})
                    wresult = find_outliers(wcurves, wparams)
                    wbad, wsevere = wresult.outliers, wresult.severe
                    wdescribe = wparams.describe()
                else:
                    rejected, rejected_severe = set(saxs.outliers), set(saxs.severe)
                    wbad = [i for i, s in enumerate(wserial2) if s in rejected]
                    wsevere = [i for i, s in enumerate(wserial2) if s in rejected_severe]
                    wdescribe = "the SAXS outliers (same exposures)"
                result.waxs = _average(wgroup, wcurves, wserial2, wbad, processed, wdescribe, result, wsevere)
                result.figures.append(("WAXS averaging", figures.averaging_figure(
                    os.path.join(processed, wgroup.name + "_avg.png"), wgroup.name, wcurves, wserial2,
                    wbad, result.waxs.average, None, wsevere)))
    if saxs.average is None:
        return background

    # -- background or sample --------------------------------------------------
    if is_background(group.name):
        result.role = "background"
        result.say("ok", f"{group.name}: background -- used for the following samples")
        waxs = result.waxs
        return _Background(group.name, saxs.average, saxs.avg_path,
                           waxs.average if waxs else None, waxs.avg_path if waxs else "")
    result.role = "sample"
    if background is None:
        result.say("warn", f"{group.name}: no background measured before it -- not subtracted")
        return background
    result.background = background.name
    _subtract(saxs, background.saxs, background.saxs_path, settings, result)
    pairs = []
    if saxs.bsub is not None:
        pairs.append((f"{group.name} − {background.name}", saxs.average, background.saxs, saxs.bsub))
    waxs = result.waxs
    if waxs is not None and waxs.average is not None:
        if background.waxs is None:
            result.say("warn", f"{waxs.group.name}: the background has no WAXS -- not subtracted")
        else:
            _subtract(waxs, background.waxs, background.waxs_path, settings, result)
            if waxs.bsub is not None:
                pairs.append((f"{waxs.group.name} (WAXS)", waxs.average, background.waxs, waxs.bsub))
    if pairs:
        result.figures.append((f"Background subtraction (background {background.name}, "
                               f"α = {settings.alpha:g})",
                               figures.subtraction_figure(os.path.join(processed, group.name + "_bsub.png"),
                                                          pairs)))
    if saxs.bsub is None:
        return background

    # -- SAXS analysis -----------------------------------------------------------
    if settings.guinier:
        try:
            result.guinier = run_autorg(saxs.bsub_path, settings.atsas_bin)
            result.say("ok", f"{group.name}: {result.guinier.summary()}")
        except AtsasError as exc:
            result.say("error", f"{group.name}: BAD data for Guinier analysis -- {exc}")
    if settings.pddf and result.guinier is not None:
        out = os.path.splitext(saxs.bsub_path)[0] + ".out"
        try:
            # q_min: autorg's first Guinier point; q_max: the setting.
            last = last_point(saxs.bsub.q, settings.pddf_q_max)
            result.gnom = run_datgnom(saxs.bsub_path, result.guinier.rg, settings.atsas_bin, out,
                                      result.guinier.first, last)
            write_pr(os.path.splitext(saxs.bsub_path)[0] + "_pr.dat", result.gnom, saxs.bsub_path)
            result.say("ok", f"{group.name}: {result.gnom.summary()}")
        except AtsasError as exc:
            result.say("error", f"{group.name}: P(r) failed -- {exc}")
    if result.guinier is not None or result.gnom is not None:
        result.figures.append(("Guinier analysis and P(r)", figures.analysis_figure(
            os.path.join(processed, group.name + "_analysis.png"), group.name, saxs.bsub,
            result.guinier, result.gnom)))
    return background


# -- the run ---------------------------------------------------------------------


def run_batch(settings: BatchSettings,
              on_progress: Callable[[int, int, str], None] | None = None,
              on_result: Callable[[SerialResult], None] | None = None,
              should_stop: Callable[[], bool] | None = None,
              write_report: bool = True) -> BatchRun:
    """Process the whole sequence; raises ValueError for a bad sequence or folder."""
    order = parse_serials(settings.serials)
    if not os.path.isdir(settings.saxs_dir):
        raise ValueError(f"SAXS folder not found: {settings.saxs_dir}")
    os.makedirs(settings.processed_dir, exist_ok=True)
    saxs_index = index_folder(settings.saxs_dir, "S")
    waxs_index = index_folder(settings.waxs_dir, "W") if settings.process_waxs else {}
    run = BatchRun(settings, order)
    background = None
    for number, serial1 in enumerate(order):
        if should_stop and should_stop():
            run.stopped = True
            break
        if on_progress:
            on_progress(number, len(order), f"serial {serial1}")
        try:
            results, background = process_serial(serial1, saxs_index, waxs_index, settings, background)
        except Exception as exc:          # one bad serial must not end the batch
            failed = SerialResult(serial1, name=f"serial {serial1}")
            failed.say("error", f"serial {serial1}: {type(exc).__name__}: {exc}")
            results = [failed]
        for result in results:
            run.results.append(result)
            _append_logs(settings, result, run.started)
            if on_result:
                on_result(result)
    run.summary_path = write_summary(run)
    if write_report:
        from .report import write_report as make_report
        if on_progress:
            on_progress(len(order), len(order), "writing the report")
        run.report_path = make_report(run)
    if on_progress:
        on_progress(len(order), len(order), "done")
    return run


def _append_logs(settings: BatchSettings, result: SerialResult, started: _dt.datetime) -> None:
    """Auto_Avg.log (averaging) and Auto_result.log (subtraction + analysis), as MATLAB."""
    folder = settings.processed_dir
    for log_name, header_needed in (("Auto_Avg.log", True), ("Auto_result.log", True)):
        path = os.path.join(folder, log_name)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as handle:
            if new and header_needed:
                handle.write(f"1-D data sets directory: {settings.saxs_dir}.\n\nTime: {started:%Y-%m-%d %H:%M:%S}.\n\n")
            handle.write(f"File name with serial #: {result.name}.\n")
            if log_name == "Auto_Avg.log":
                for detector in (result.saxs, result.waxs):
                    if detector is None:
                        continue
                    handle.write(f"   Total {detector.n_shots} scans in this serial: "
                                 f"{' '.join(map(str, detector.serial2))}.\n")
                    handle.write(f"   Outliers scan #: {' '.join(map(str, detector.outliers))}.\n")
                    handle.write(f"   (severe: {' '.join(map(str, detector.severe)) or 'none'}; "
                                 f"minor: {' '.join(map(str, detector.minor)) or 'none'})\n")
                    if detector.avg_path:
                        handle.write(f"   Averaged data file name: {detector.avg_path}.\n")
                if result.damage is not None:
                    handle.write(f"   {result.damage.verdict}\n")
                handle.write("\n")
            else:
                if result.role == "background":
                    handle.write("  This is a Buffer data.\n\n\n")
                elif result.role == "sample":
                    handle.write("  This is a Sample data.\n")
                    if result.background:
                        handle.write(f"  Background: {result.background}\n")
                    if result.guinier:
                        g = result.guinier
                        handle.write(f"  Rg =  {g.rg:6.2f}  +/-  {g.rg_err:6.2f};  Io =  {g.i0:.3E}  +/-  {g.i0_err:.2E}\n")
                        handle.write(f"  Quality : {round(g.quality * 100):3d}%; Aggregated: {g.aggregation:4.2f}\n")
                    if result.gnom:
                        handle.write(f"  Dmax = {result.gnom.dmax:.1f}; Rg(P(r)) = {result.gnom.rg:.2f}; "
                                     f"I0(P(r)) = {result.gnom.i0:.3E}\n")
                    handle.write("\n\n")
                for level, text in result.messages:
                    if level == "error":
                        handle.write(f"  {text}\n")


SUMMARY_COLUMNS = ["serial1", "name", "type", "shots", "outliers", "background", "Rg", "Rg_err", "I0",
                   "I0_err", "Guinier_quality", "Dmax", "Rg_Pr", "I0_Pr", "GNOM_estimate", "damage",
                   "avg_file", "bsub_file"]


def summary_row(result: SerialResult) -> list:
    saxs, g, p = result.saxs, result.guinier, result.gnom

    def fmt(value, spec):
        return "" if value is None or (isinstance(value, float) and not np.isfinite(value)) else format(value, spec)

    return [result.serial1, result.name, result.role or "failed",
            saxs.n_shots if saxs else "", " ".join(map(str, saxs.outliers)) if saxs else "",
            result.background,
            fmt(g.rg if g else None, ".3f"), fmt(g.rg_err if g else None, ".3f"),
            fmt(g.i0 if g else None, ".5e"), fmt(g.i0_err if g else None, ".3e"),
            fmt(g.quality if g else None, ".3f"),
            fmt(p.dmax if p else None, ".2f"), fmt(p.rg if p else None, ".3f"),
            fmt(p.i0 if p else None, ".5e"), fmt(p.total_estimate if p else None, ".3f"),
            result.damage.verdict if result.damage else "",
            saxs.avg_path if saxs else "", saxs.bsub_path if saxs else ""]


def write_summary(run: BatchRun) -> str:
    base = os.path.splitext(run.settings.report_name or DEFAULT_REPORT)[0]
    path = os.path.join(run.settings.processed_dir, base + "_summary.csv")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(SUMMARY_COLUMNS)
        for result in run.results:
            writer.writerow(summary_row(result))
    return path
