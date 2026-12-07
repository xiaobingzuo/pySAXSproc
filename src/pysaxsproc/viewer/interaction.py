"""Pure geometry helpers for mouse interaction on the image canvas.

Qt-free and matplotlib-free on purpose: the mouse handling in
:mod:`pysaxsproc.viewer.canvas` is the part that cannot be exercised
headlessly, so everything that is arithmetic rather than event plumbing
lives here where it can be unit-tested.
"""

from __future__ import annotations

#: How far the pointer may move between press and release and still count as
#: a click rather than a drag, in screen pixels.  Five is roughly the slop of
#: a deliberate click on a trackpad; much smaller and picking a beam centre
#: becomes a test of steady hands, much larger and small zoom boxes are
#: swallowed.
DRAG_THRESHOLD_PX = 5.0


def is_drag(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    threshold: float = DRAG_THRESHOLD_PX,
) -> bool:
    """True if a press at (x0, y0) released at (x1, y1) was a drag.

    Coordinates are in screen pixels.  Compared per-axis rather than by
    Euclidean distance, so a long, perfectly horizontal drag still counts.
    """
    return abs(x1 - x0) > threshold or abs(y1 - y0) > threshold


def shift_limits(limits: tuple[float, float], delta: float) -> tuple[float, float]:
    """Slide an axis range by ``delta`` data units."""
    low, high = limits
    return (low + delta, high + delta)


def zoom_limits(
    limits: tuple[float, float], centre: float, factor: float
) -> tuple[float, float]:
    """Scale an axis range about ``centre``.

    ``factor < 1`` zooms in.  The point under ``centre`` keeps its screen
    position, which is what makes scroll-wheel zoom feel anchored.
    """
    low, high = limits
    return (centre + (low - centre) * factor, centre + (high - centre) * factor)


def ordered_span(a: float, b: float) -> tuple[float, float]:
    """The two values low-first, so a drag works in any direction."""
    return (a, b) if a <= b else (b, a)
