"""Running ATSAS: ``autorg`` (Guinier) and ``datgnom`` (P(r) / PDDF).

As bioSAXSmatV4 (autoRgMat.m, callAutoGnom.m)::

    autorg <file> -f ssv           -> Rg  σRg  I0  σI0  first  last  quality  aggregation  file
    datgnom <file> -r <Rg> -o <out>  -> GNOM .out file (fit + P(r))

The P(r) q range: q_min is autorg's first Guinier point, passed to datgnom as
``--first`` (so the points hidden by the beamstop are left out, as ATSAS's own
pipeline does), and q_max (default 0.35 Å⁻¹) as ``--last`` = the last point
with q <= q_max (:func:`last_point`).
The programs are run without a shell, so paths with spaces are safe.

The ATSAS ``bin`` folder is a setting; :func:`find_atsas` guesses one from
``$ATSAS``, the ``PATH`` and ``C:\\ATSAS*`` / ``C:\\Program Files\\ATSAS*``.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

import numpy as np

TIMEOUT_S = 120
_EXE = ".exe" if os.name == "nt" else ""


def program(atsas_bin: str, name: str) -> str:
    return os.path.join(atsas_bin, name + _EXE) if atsas_bin else name


def find_atsas() -> str:
    """A likely ATSAS ``bin`` folder, or "" when none is found."""
    candidates = []
    env = os.environ.get("ATSAS")
    if env:
        candidates += [os.path.join(env, "bin"), env]
    found = shutil.which("autorg")
    if found:
        candidates.append(os.path.dirname(found))
    if os.name == "nt":
        for pattern in (r"C:\ATSAS*\bin", r"C:\ATSAS*\*\bin", r"C:\Program Files\ATSAS*\bin",
                        r"C:\Program Files*\ATSAS*\*\bin"):
            candidates += sorted(glob.glob(pattern), reverse=True)    # newest version first
    for folder in candidates:
        if os.path.isfile(os.path.join(folder, "autorg" + _EXE)):
            return os.path.normpath(folder)
    return ""


def check_atsas(atsas_bin: str) -> tuple[bool, str]:
    """(ok, message) -- are autorg and datgnom there and runnable?"""
    missing = [name for name in ("autorg", "datgnom")
               if not os.path.isfile(program(atsas_bin, name))]
    if missing:
        return False, f"not found in {atsas_bin or '(no folder)'}: {', '.join(missing)}"
    try:
        done = _run([program(atsas_bin, "autorg"), "--version"], os.getcwd())
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot run autorg: {exc}"
    version = (done.stdout or done.stderr).strip().splitlines()
    return True, version[0] if version else "autorg found"


def _run(args: list[str], cwd: str) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)    # no console flashing on Windows
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_S,
                          creationflags=flags)


class AtsasError(RuntimeError):
    pass


@dataclass
class GuinierResult:
    rg: float
    rg_err: float
    i0: float
    i0_err: float
    first: int          # 1-based point numbers of the Guinier range, as autorg prints
    last: int
    quality: float      # 0..1
    aggregation: float  # autorg's aggregation check

    def summary(self) -> str:
        return (f"Rg = {self.rg:.2f} ± {self.rg_err:.2f} Å;  I(0) = {self.i0:.3e} ± {self.i0_err:.2e};  "
                f"points {self.first}–{self.last};  quality {round(100 * self.quality)}%")


def run_autorg(data_file: str, atsas_bin: str) -> GuinierResult:
    folder = os.path.dirname(os.path.abspath(data_file))
    try:
        done = _run([program(atsas_bin, "autorg"), os.path.basename(data_file), "-f", "ssv"], folder)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AtsasError(f"autorg failed to run: {exc}") from exc
    return parse_autorg(done.stdout, done.stderr)


def parse_autorg(stdout: str, stderr: str = "") -> GuinierResult:
    for line in stdout.splitlines():
        fields = line.split()
        if len(fields) >= 8:
            try:
                numbers = [float(v) for v in fields[:8]]
            except ValueError:
                continue
            return GuinierResult(numbers[0], numbers[1], numbers[2], numbers[3],
                                 int(numbers[4]), int(numbers[5]), numbers[6], numbers[7])
    message = (stderr or stdout).strip().splitlines()
    raise AtsasError("autorg found no Guinier region" + (f": {message[-1]}" if message else ""))


@dataclass
class GnomResult:
    out_file: str
    rg: float = float("nan")          # real space
    rg_err: float = float("nan")
    i0: float = float("nan")
    i0_err: float = float("nan")
    dmax: float = float("nan")
    total_estimate: float = float("nan")
    quality: str = ""                 # "a REASONABLE solution" ...
    fit: np.ndarray = field(default_factory=lambda: np.zeros((0, 5)))   # s, Jexp, err, Jreg, Ireg
    pr: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))    # r, P(r), err

    def summary(self) -> str:
        return (f"Dmax = {self.dmax:.1f} Å;  real-space Rg = {self.rg:.2f} ± {self.rg_err:.2f} Å;  "
                f"I(0) = {self.i0:.3e};  total estimate {self.total_estimate:.2f} ({self.quality})")


#: Default upper q of the P(r) (GNOM) fit, Å⁻¹.
PDDF_Q_MAX = 0.35
#: Fewest points datgnom is asked to fit.
MIN_GNOM_POINTS = 10


def last_point(q: np.ndarray, q_max: float) -> int:
    """1-based number of the last point with q <= q_max (data in ascending q)."""
    return int(np.count_nonzero(np.asarray(q) <= q_max))


def run_datgnom(data_file: str, rg: float, atsas_bin: str, out_file: str, first: int | None = None,
                last: int | None = None) -> GnomResult:
    """``first`` / ``last``: 1-based point numbers of the q range (None = datgnom's choice)."""
    if first and last and last - first + 1 < MIN_GNOM_POINTS:
        raise AtsasError(f"only {max(last - first + 1, 0)} points between q_min (point {first}) and "
                         f"q_max (point {last})")
    folder = os.path.dirname(os.path.abspath(data_file))
    args = [program(atsas_bin, "datgnom"), os.path.basename(data_file), "-r", f"{rg:.4f}",
            "-o", os.path.abspath(out_file)]
    if first and first > 1:
        args.append(f"--first={first}")
    if last:
        args.append(f"--last={last}")
    if os.path.isfile(out_file):          # never read a stale result from an earlier run
        os.remove(out_file)
    try:
        done = _run(args, folder)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AtsasError(f"datgnom failed to run: {exc}") from exc
    if not os.path.isfile(out_file):
        message = (done.stderr or done.stdout).strip().splitlines()
        raise AtsasError("datgnom produced no output" + (f": {message[-1]}" if message else ""))
    return parse_gnom_out(out_file)


_NUMBER = r"([-+]?\d*\.?\d+(?:[EeDd][-+]?\d+)?)"


def _value(text: str, label: str) -> tuple[float, float]:
    match = re.search(re.escape(label) + r":?\s+" + _NUMBER + r"(?:\s*\+-\s*" + _NUMBER + ")?", text)
    if not match:
        return float("nan"), float("nan")
    value = float(match.group(1).replace("D", "E"))
    error = float(match.group(2).replace("D", "E")) if match.group(2) else float("nan")
    return value, error


def parse_gnom_out(path: str) -> GnomResult:
    """Read a GNOM 5 (ATSAS 3/4) ``.out`` file."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    result = GnomResult(out_file=path)
    result.rg, result.rg_err = _value(text, "Real space Rg")
    result.i0, result.i0_err = _value(text, "Real space I(0)")
    match = re.search(r"Real space range:\s+" + _NUMBER + r"\s+to\s+" + _NUMBER, text)
    if match:
        result.dmax = float(match.group(2))
    match = re.search(r"Total Estimate:\s+" + _NUMBER + r"\s*\(([^)]*)\)", text)
    if match:
        result.total_estimate = float(match.group(1))
        result.quality = match.group(2).strip()
    fit_rows, pr_rows, section = [], [], None
    for line in text.splitlines():
        if "Experimental Data and Fit" in line:
            section = "fit"
            continue
        if "Real Space Data" in line:
            section = "pr"
            continue
        if "####" in line:
            section = None
            continue
        fields = line.split()
        try:
            numbers = [float(v.replace("D", "E")) for v in fields]
        except ValueError:
            continue
        if section == "fit" and len(numbers) == 5:
            fit_rows.append(numbers)
        elif section == "pr" and len(numbers) == 3:
            pr_rows.append(numbers)
    if fit_rows:
        result.fit = np.array(fit_rows)
    if pr_rows:
        result.pr = np.array(pr_rows)
    if not pr_rows:
        raise AtsasError(f"{os.path.basename(path)}: no P(r) in the GNOM output")
    return result


def write_pr(path: str, gnom: GnomResult, source: str) -> None:
    """``<name>_pr.dat``: r, P(r), error (as callAutoGnom's _pr.dat, with a header)."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"% P(r) from datgnom: {os.path.basename(gnom.out_file)} (data {os.path.basename(source)})\n")
        handle.write(f"% Dmax : {gnom.dmax:.2f}\n% Rg : {gnom.rg:.3f} +- {gnom.rg_err:.3f}\n")
        handle.write(f"% I0 : {gnom.i0:.5e} +- {gnom.i0_err:.3e}\n% \n% r(A)   P(r)   P(r)_err\n")
        for row in gnom.pr:
            handle.write("\t".join(f"{v:.6e}" for v in row) + "\n")
