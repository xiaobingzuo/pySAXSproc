"""Number fields that change only by typing.

Plain Qt spin boxes also step on their arrow buttons, on the mouse wheel and
on the ↑/↓/PgUp/PgDn keys.  In a long, scrolling settings panel the wheel is
the dangerous one: scrolling past a field silently changes its value.  These
subclasses show no arrows and pass wheel and step keys on unhandled -- the
wheel then scrolls the panel as expected.  A value is committed on Enter or
when the field loses focus (with keyboard tracking off, as the panels set it).

Used by the 2D → 1D tab at the user's request (2026-12-03).
"""

from __future__ import annotations

from .qtcompat import QtCore, QtWidgets

_STEP_KEYS = {
    QtCore.Qt.Key.Key_Up,
    QtCore.Qt.Key.Key_Down,
    QtCore.Qt.Key.Key_PageUp,
    QtCore.Qt.Key.Key_PageDown,
}


class _TypedMixin:
    def _typed_setup(self) -> None:
        self.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)
        # Wheel focus would let a scroll grab the field; click/tab focus only.
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt override
        event.ignore()  # -> the scroll area scrolls instead

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.key() in _STEP_KEYS:
            event.ignore()
            return
        super().keyPressEvent(event)

    def stepBy(self, steps: int) -> None:  # noqa: N802 - Qt override
        """No stepping by any route."""


class TypedDoubleSpinBox(_TypedMixin, QtWidgets.QDoubleSpinBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._typed_setup()


class TypedSpinBox(_TypedMixin, QtWidgets.QSpinBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._typed_setup()
