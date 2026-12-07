"""Beamline / HDF5-layout detection.

The MATLAB original (``SAXSimageviewer.m`` ``loadImage``) sniffs the beamline
by running a chain of ``try``/``catch`` probes against the HDF5 file until one
succeeds.  That logic is brittle and order-dependent, so here it is expressed
as an explicit ordered list of probes against a small abstract interface
(:class:`H5Probe`).  The benefit is that it can be unit-tested with a fake
probe -- no HDF5 file and no h5py needed.

The probe order below intentionally reproduces MATLAB's, because the order is
load-bearing: an APS 12-ID file would also satisfy some of the later checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class H5Probe(Protocol):
    """Minimal read-only view of an HDF5 file, for format sniffing."""

    def has_dataset(self, path: str) -> bool:
        """True if ``path`` names an existing dataset or group."""

    def read_string(self, path: str) -> str | None:
        """Read a dataset as text, or None if absent/unreadable."""

    def read_attribute(self, path: str, name: str) -> object | None:
        """Read an attribute, or None if absent."""

    def top_level_groups(self) -> list[str]:
        """Names of groups directly under the root."""


@dataclass
class BeamlineLayout:
    """Result of sniffing: which beamline, and where the image data lives."""

    beamline: str
    entry: str
    #: True when the caller must ask the user which group/detector to use
    #: before ``entry`` is meaningful (NSLS-II LiX files hold several).
    needs_group_choice: bool = False
    #: Candidate group names, populated only when ``needs_group_choice``.
    candidate_groups: tuple[str, ...] = ()


#: Dataset paths per beamline family.
ENTRY_APS_12ID = "/entry/data/data"
ENTRY_DP = "/dp"
ENTRY_LIX_SAXS = "/{group}/pil/data/pil1M_image"
ENTRY_LIX_WAXS = "/{group}/pil/data/pilW2_image"


def detect_layout(probe: H5Probe) -> BeamlineLayout:
    """Identify the beamline convention used by an HDF5 file.

    Mirrors the MATLAB probe order:

    1. a ``/dp`` dataset             -> 'dp'
    2. ``/entry/instrument/source/facility_beamline`` -> APS 12-ID family
    3. root attribute ``detectors``  -> NSLS-II LiX
    4. otherwise                     -> assume 12-ID

    Unlike MATLAB this never prompts; when a LiX file is found the caller is
    told via :attr:`BeamlineLayout.needs_group_choice` and decides how to ask.
    """
    if probe.has_dataset(ENTRY_DP):
        return BeamlineLayout(beamline="dp", entry=ENTRY_DP)

    facility = probe.read_string("/entry/instrument/source/facility_beamline")
    if facility:
        return BeamlineLayout(beamline=facility.strip(), entry=ENTRY_APS_12ID)

    if probe.read_attribute("/", "detectors") is not None:
        groups = tuple(probe.top_level_groups())
        return BeamlineLayout(
            beamline="NSLSII-LiX",
            entry="",
            needs_group_choice=True,
            candidate_groups=groups,
        )

    # MATLAB's final fallback.  Note it does NOT verify that /entry/data/data
    # exists -- a genuinely unknown file fails later, at read time, with a
    # clearer error than a guess here would give.
    return BeamlineLayout(beamline="12-ID", entry=ENTRY_APS_12ID)


def lix_entry(group: str, detector: str = "SAXS") -> tuple[str, str]:
    """Build the (beamline, dataset path) pair for an NSLS-II LiX group.

    ``group`` may be given with or without a leading slash.
    """
    group = group.strip("/")
    if detector.upper() == "WAXS":
        return "NSLSII-LiX-WAXS", ENTRY_LIX_WAXS.format(group=group)
    return "NSLSII-LiX", ENTRY_LIX_SAXS.format(group=group)
