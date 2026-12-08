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


#: Zoom step of the zoom buttons and +/- keys (the wheel uses 0.8 / 1.25).
ZOOM_STEP = 1.5
#: Arrow keys pan by this fraction of the visible range.
PAN_STEP = 0.1


def zoom_view(view: tuple[float, float, float, float], factor: float,
              centre: tuple[float, float] | None = None,
              full: tuple[float, float, float, float] | None = None) -> tuple[float, float, float, float]:
    """Zoom ``view`` = (x_min, x_max, y_min, y_max) by ``factor`` about
    ``centre`` (default: the middle of the view).  ``factor < 1`` zooms in.

    Zooming out never goes past the full image: once the new view would be at
    least as large as ``full`` in both directions, ``full`` is returned --
    so zooming out always ends on the whole image, never on a small picture
    in a sea of empty axes.
    """
    x_min, x_max, y_min, y_max = view
    if centre is None:
        centre = ((x_min + x_max) / 2, (y_min + y_max) / 2)
    x_low, x_high = zoom_limits((x_min, x_max), centre[0], factor)
    y_low, y_high = zoom_limits((y_min, y_max), centre[1], factor)
    if full is not None and factor > 1:
        full_width, full_height = full[1] - full[0], full[3] - full[2]
        if (x_high - x_low) >= full_width and (y_high - y_low) >= full_height:
            return full
    return (x_low, x_high, y_low, y_high)


def pan_view(view: tuple[float, float, float, float], dx: float, dy: float) -> tuple[float, float, float, float]:
    """Move ``view`` by fractions ``dx``, ``dy`` of its own width and height."""
    x_min, x_max, y_min, y_max = view
    shift_x, shift_y = dx * (x_max - x_min), dy * (y_max - y_min)
    return (x_min + shift_x, x_max + shift_x, y_min + shift_y, y_max + shift_y)

