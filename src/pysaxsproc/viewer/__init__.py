"""2-D image viewer (Phase 1: the ``SAXSimageviewer.m`` port).

Only :mod:`~pysaxsproc.viewer.scaling` is importable without Qt, and that is
deliberate: the display maths that is easy to get wrong lives there and is
unit-tested headlessly.  The widget modules (``canvas``, ``browser``,
``panel``) import Qt at module level and are pulled in by
:mod:`pysaxsproc.app`, so headless use of the model and io layers never
requires PyQt6.
"""

from .scaling import COLORMAPS, SCALINGS, apply_scaling, auto_limits

__all__ = [
    "COLORMAPS",
    "SCALINGS",
    "apply_scaling",
    "auto_limits",
]
