"""Batch SAXS/WAXS processing (Phase 6; bioSAXSmatV4's "Avg by serials"):
outlier rejection and averaging per serial1, background subtraction with the
latest buffer, Guinier and P(r) through ATSAS, and a Word report.

Everything importable from here is Qt-free; the tab is
:mod:`pysaxsproc.batch.panel`.
"""

from .atsas import AtsasError, GnomResult, GuinierResult, check_atsas, find_atsas, parse_autorg, parse_gnom_out
from .outliers import METHODS, DamageTrend, OutlierParams, OutlierResult, damage_trend, find_outliers
from .pipeline import BatchRun, BatchSettings, SerialResult, run_batch
from .serials import index_folder, is_background, parse_serials

__all__ = [
    "AtsasError", "BatchRun", "BatchSettings", "DamageTrend", "GnomResult", "GuinierResult", "METHODS",
    "OutlierParams", "OutlierResult", "SerialResult", "check_atsas", "damage_trend", "find_atsas",
    "find_outliers", "index_folder", "is_background", "parse_autorg", "parse_gnom_out", "parse_serials",
    "run_batch",
]
