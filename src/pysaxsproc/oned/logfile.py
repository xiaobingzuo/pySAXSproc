"""Measurement Log files and the SAXS / WAXS file-naming scheme.

The Log file (a SPEC-style text file) has one ``#Z`` line per exposure::

    #Z Stest239_00028_00001.tif  ...  <date> ...

The first word after ``#Z`` is the image file name -- the only field both
SAXSLee (``SAXSLee_openspec.m``) and SWAXSmerge (``parseLogFile``) rely on.
Its 1-D counterpart is the same name with ``.dat``, in the detector's
``Averaged`` folder:

* ``S<sample>_<serial1>_<serial2>`` -- a SAXS shot; its WAXS twin is the same
  name starting with ``W`` (``WAXS/Averaged``);
* ``P<sample>_...`` -- a PE-detector shot (``PE/Averaged``, no WAXS twin).

One **measurement** has a unique ``serial1``; ``serial2`` numbers its
repeated shots, 1 to n.  Measurements are what get averaged.

``#B <beamline>`` (e.g. ``#B 12IDB``) is read when present.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

#: Weekday-month-day-time-year, as SPEC writes dates ("Tue Mar 01 10:00:00 2022").
_DATE = re.compile(r"[A-Z][a-z]{2} [A-Z][a-z]{2} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4}")


@dataclass
class LogEntry:
    stem: str            # file name without extension, e.g. "Stest239_00028_00001"
    line: str = ""       # the rest of the #Z line
    date: str = ""


@dataclass
class ShotName:
    stem: str
    detector: str        # "S", "P" or "" (unrecognised)
    sample: str          # e.g. "test239"
    serial1: str         # "" when the name has no serial numbers
    serial2: str


def parse_name(stem: str) -> ShotName:
    """Split ``S<sample>_<serial1>_<serial2>`` from the right.

    Sample names may contain underscores themselves, so only the last two
    underscore-separated fields are taken as serial numbers -- and only when
    both are digits.
    """
    stem_core = strip_data_extension(stem)      # folder mode keeps the extension
    detector = stem_core[:1].upper() if stem_core[:1].upper() in ("S", "P", "W") else ""
    body = stem_core[1:] if detector else stem_core
    parts = body.rsplit("_", 2)
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        return ShotName(stem, detector, parts[0], parts[1], parts[2])
    return ShotName(stem, detector, body, "", "")


def parse_log(path: str) -> tuple[list[LogEntry], str]:
    """``#Z`` entries (first occurrence of each file only) and the ``#B`` beamline."""
    entries: list[LogEntry] = []
    seen: set[str] = set()
    beamline = ""
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if line.startswith("#B") and not beamline:
                beamline = line[2:].strip().split()[0] if line[2:].strip() else ""
                continue
            if not line.startswith("#Z"):
                continue
            rest = line[2:].strip()
            if not rest:
                continue
            first, _, remainder = rest.partition(" ")
            stem = os.path.splitext(os.path.basename(first))[0]
            if stem in seen:
                continue
            seen.add(stem)
            match = _DATE.search(remainder)
            entries.append(LogEntry(stem=stem, line=remainder.strip(),
                                    date=match.group(0) if match else ""))
    return entries, beamline


@dataclass
class Measurement:
    """One sample measurement (unique serial1) and its repeated shots."""

    key: str                 # "S<sample>_<serial1>" -- also the averaged file's base
    detector: str            # "S" (SAXS + WAXS) or "P" (PE)
    sample: str
    serial1: str
    shots: list[str] = field(default_factory=list)   # shot stems, in serial2 order

    @property
    def label(self) -> str:
        return f"{self.key}  ({len(self.shots)} shot{'s' if len(self.shots) != 1 else ''})"


def group_measurements(stems: list[str]) -> list[Measurement]:
    """Group shot names into measurements, keeping first-seen order.

    A ``W`` file is not listed on its own when its ``S`` twin is in the list
    (the S entry stands for both); a WAXS file with no SAXS twin is listed.
    """
    groups: dict[str, Measurement] = {}
    present = set(stems)
    for stem in stems:
        name = parse_name(stem)
        if name.detector == "W" and "S" + stem[1:] in present:
            continue
        if name.serial1:
            key = f"{name.detector}{name.sample}_{name.serial1}"
        else:
            key = stem
        if key not in groups:
            groups[key] = Measurement(key, name.detector or "S", name.sample, name.serial1)
        groups[key].shots.append(stem)
    for measurement in groups.values():
        measurement.shots.sort(key=lambda s: (parse_name(s).serial2.zfill(9), s))
    return list(groups.values())


#: Extensions listed when a folder is opened directly (1-D text data).
DATA_EXTENSIONS: tuple[str, ...] = (".dat", ".avg", ".txt", ".csv", ".chi", ".xy")


def strip_data_extension(name: str) -> str:
    """Drop a 1-D data extension (.dat, .avg ...) -- and only that: sample names
    may contain dots ("Ssample1.5_00028_00001")."""
    base, ext = os.path.splitext(name)
    return base if ext.lower() in DATA_EXTENSIONS else name


def files_in_folder(folder: str) -> list[str]:
    """Every 1-D data file in ``folder`` (names with extension), sorted by name."""
    if not os.path.isdir(folder):
        return []
    return sorted((name for name in os.listdir(folder)
                   if os.path.splitext(name)[1].lower() in DATA_EXTENSIONS
                   and os.path.isfile(os.path.join(folder, name))),
                  key=str.lower)


def stems_in_folder(folder: str) -> list[str]:
    """Shot names from the ``.dat`` files of a folder (when there is no Log file)."""
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.splitext(name)[0] for name in os.listdir(folder)
                  if name.lower().endswith(".dat") and name[:1].upper() in ("S", "P"))


@dataclass
class DataFolders:
    """Where the 1-D files are read from and written to.

    Defaults, relative to the Log file's folder (as SAXSLee / SWAXSmerge):
    ``SAXS/Averaged``, ``WAXS/Averaged``, ``PE/Averaged`` for the input,
    ``Processed`` for averaged curves, ``SWAXS/Merged`` for merged ones,
    ``Log`` for the per-shot ``.meta`` files.
    """

    root: str = ""
    saxs: str = ""
    waxs: str = ""
    pe: str = ""
    processed: str = ""
    merged: str = ""
    #: Appended to a shot name to make its file name: ".dat" for Log files
    #: and measurement roots; "" when a folder is opened directly, where the
    #: listed names already carry their own extension (.dat, .avg ...).
    extension: str = ".dat"

    @classmethod
    def defaults(cls, root: str) -> "DataFolders":
        return cls(
            root=root,
            saxs=os.path.join(root, "SAXS", "Averaged"),
            waxs=os.path.join(root, "WAXS", "Averaged"),
            pe=os.path.join(root, "PE", "Averaged"),
            processed=os.path.join(root, "Processed"),
            merged=os.path.join(root, "SWAXS", "Merged"),
        )

    def saxs_file(self, stem: str) -> str:
        """The 1-D file of a shot: PE shots in the PE folder, others in SAXS."""
        folder = self.pe if stem[:1].upper() == "P" else self.saxs
        return os.path.join(folder, stem + self.extension)

    def waxs_file(self, stem: str) -> str | None:
        """The WAXS twin of a SAXS shot (None for PE shots)."""
        if stem[:1].upper() in ("P", "W"):
            return None
        return os.path.join(self.waxs, "W" + stem[1:] + self.extension)

    @classmethod
    def single_folder(cls, folder: str) -> "DataFolders":
        """A folder opened directly: SAXS, WAXS and PE files all read from it.

        Output goes where it would for the measurement the folder belongs to:
        for ``<root>/Processed`` or ``<root>/SAXS/Averaged``, ``<root>`` is the
        measurement folder (``<root>/Processed``, ``<root>/SWAXS/Merged``).
        """
        folder = os.path.normpath(folder)
        parent = os.path.dirname(folder)
        root = parent
        if (os.path.basename(folder).lower() == "averaged"
                and os.path.basename(parent).upper() in ("SAXS", "WAXS", "PE")):
            root = os.path.dirname(parent)
        defaults = cls.defaults(root)
        return cls(root=root, saxs=folder, waxs=folder, pe=folder,
                   processed=defaults.processed, merged=defaults.merged, extension="")

    def meta_file(self, stem: str) -> str:
        """``<root>/Log/L<rest>.meta`` -- SAXSLee_loadmeta's rule."""
        return os.path.join(self.root, "Log", "L" + stem[1:] + ".meta")
