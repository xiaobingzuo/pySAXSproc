"""Serial-number sequences and finding the shots of one serial1.

A sequence such as ``"1-5,8, 25-30, 12-15"`` or ``"1:5;8,25:30,12:15"``
means 1, 2, 3, 4, 5, 8, 25, …, 30, 12, …, 15 -- in that order (the order the
buffers and samples were measured matters for background subtraction).
``,`` and ``;`` separate items; ``a-b`` and ``a:b`` are inclusive ranges;
MATLAB's ``a:step:b`` also works.  A number given twice is processed once,
at its first position.

File names follow the 12-ID convention ``S<sample>_<serial1>_<serial2>.dat``
(SAXS) and ``W…`` (WAXS); see :func:`pysaxsproc.oned.logfile.parse_name`.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from ..oned.logfile import files_in_folder, parse_name, strip_data_extension

_RANGE = re.compile(r"^(\d+)\s*(?:[-:]\s*(\d+)\s*(?::\s*(\d+))?)?$")

#: Names containing one of these (case-insensitive) are backgrounds.
BACKGROUND_TAGS = ("buf", "bkg")


def parse_serials(text: str) -> list[int]:
    """``"1-5,8, 25-30"`` -> [1, 2, 3, 4, 5, 8, 25, ...]; raises ValueError."""
    result: list[int] = []
    seen: set[int] = set()
    for item in re.split(r"[,;]", text):
        item = item.strip()
        if not item:
            continue
        match = _RANGE.match(item)
        if not match:
            raise ValueError(f"cannot read {item!r}: use numbers and ranges like 1-5 or 1:5")
        first, second, third = match.groups()
        if second is None:
            numbers = [int(first)]
        elif third is None:
            start, stop = int(first), int(second)
            numbers = list(range(start, stop + 1)) if stop >= start else list(range(start, stop - 1, -1))
        else:                       # MATLAB a:step:b
            start, step, stop = int(first), int(second), int(third)
            if step <= 0:
                raise ValueError(f"step must be positive in {item!r}")
            numbers = list(range(start, stop + 1, step))
        for number in numbers:
            if number not in seen:
                seen.add(number)
                result.append(number)
    if not result:
        raise ValueError("no serial numbers given")
    return result


def is_background(name: str) -> bool:
    lower = os.path.basename(name).lower()
    return any(tag in lower for tag in BACKGROUND_TAGS)


@dataclass
class Shot:
    path: str
    stem: str          # file name without extension
    sample: str
    serial1: int
    serial2: int


@dataclass
class SerialGroup:
    """All shots of one serial1 (one detector)."""

    serial1: int
    sample: str
    detector: str                       # "S" or "W"
    shots: list[Shot] = field(default_factory=list)
    width: int = 5                      # zero padding of serial1 in the names

    @property
    def name(self) -> str:
        """``S<sample>_<serial1>`` -- the averaged curve's name."""
        return f"{self.detector}{self.sample}_{self.serial1:0{self.width}d}"


def index_folder(folder: str, detector: str) -> dict[int, list[SerialGroup]]:
    """serial1 -> groups found in ``folder`` for detector ``"S"`` or ``"W"``.

    In the SAXS folder, names without a detector letter are accepted too; P
    (PE) and the other detector's files are ignored, so SAXS and WAXS may
    share one folder.  Normally there is one group per serial1; more mean the
    same serial1 was used for differently named samples.
    """
    groups: dict[tuple[int, str], SerialGroup] = {}
    for name in files_in_folder(folder):
        if "_bsub" in name.lower():
            continue
        parsed = parse_name(name)
        if not parsed.serial1:
            continue
        if detector == "S" and parsed.detector not in ("S", ""):
            continue
        if detector == "W" and parsed.detector != "W":
            continue
        serial1 = int(parsed.serial1)
        key = (serial1, parsed.sample)
        group = groups.get(key)
        if group is None:
            group = groups[key] = SerialGroup(serial1, parsed.sample, parsed.detector,
                                              width=len(parsed.serial1))
        group.shots.append(Shot(os.path.join(folder, name), strip_data_extension(name),
                                parsed.sample, serial1, int(parsed.serial2)))
    result: dict[int, list[SerialGroup]] = {}
    for (serial1, _sample), group in sorted(groups.items()):
        group.shots.sort(key=lambda shot: shot.serial2)
        result.setdefault(serial1, []).append(group)
    return result
