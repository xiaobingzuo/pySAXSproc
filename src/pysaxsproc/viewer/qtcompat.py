"""Qt binding import with a readable failure message.

Everything Qt-dependent imports its widgets from here, so (a) there is one
place to switch bindings and (b) an import failure produces an actionable
message instead of a bare traceback halfway down the widget tree.

Two failures are distinguished, because they need opposite fixes and the
second one is easy to misdiagnose as the first:

* PyQt6 is not installed at all -> install it.
* PyQt6 is installed but its binary modules will not load -> the install is
  broken (version skew between the PyQt6 wheels, a stale MSVC runtime, or a
  second Qt build in the environment).  Installing more will not help, so
  the message points at ``tools/diagnose_qt.py`` instead of guessing.
"""

from __future__ import annotations

_NOT_INSTALLED = (
    "pySAXSproc's GUI needs PyQt6 and matplotlib, and PyQt6 was not found.\n"
    "\n"
    "  conda env create -f environment.yml && conda activate pysaxs\n"
    "or\n"
    "  pip install -r requirements.txt\n"
    "\n"
    "The model and io layers work without them, so scripted reduction is\n"
    "still possible in a headless environment."
)

_BROKEN_INSTALL = (
    "PyQt6 is installed, but loading its Qt libraries failed.\n"
    "\n"
    "This is a problem with the PyQt6 installation itself, not with\n"
    "pySAXSproc -- the same failure happens with:\n"
    "\n"
    '    python -c "from PyQt6 import QtCore; print(QtCore.QT_VERSION_STR)"\n'
    "\n"
    "Run that first to confirm.  Then, for a full report of which DLL is\n"
    "failing and why:\n"
    "\n"
    "    python tools/diagnose_qt.py\n"
    "\n"
    "Known causes, in rough order of likelihood on Windows:\n"
    "\n"
    "1. The three PyQt6 wheels are at mismatched versions.  `PyQt6` holds\n"
    "   compiled bindings, `PyQt6-Qt6` holds the Qt DLLs, and they must\n"
    "   agree.  Pin them together:\n"
    '       pip install --force-reinstall "PyQt6==6.7.1" \\\n'
    '           "PyQt6-Qt6==6.7.1" "PyQt6-sip==13.8.0"\n'
    "2. An outdated Microsoft Visual C++ 2015-2022 Redistributable.  Recent\n"
    "   Qt builds import symbols that older runtimes do not export, which\n"
    "   reads as 'the specified procedure could not be found'.\n"
    "3. A second Qt6 build in the environment (e.g. a conda `pyqt`), so that\n"
    "   PyQt6 binds against the wrong DLLs.  Check with:\n"
    '       conda list "^(pyqt|qt6|qt-main)"\n'
    "   Anything there marked other than `pypi_0` is a second Qt.\n"
    "\n"
    "Original error: {error}"
)


def _is_dll_failure(exc: ImportError) -> bool:
    """True when PyQt6 exists but cannot load its binary dependencies.

    ``ModuleNotFoundError`` means it simply is not installed; a plain
    ``ImportError`` from an extension module ("DLL load failed", "cannot open
    shared object file") means it is installed but broken.
    """
    return not isinstance(exc, ModuleNotFoundError)


try:
    from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401
except ImportError as exc:  # pragma: no cover - depends on the environment
    if _is_dll_failure(exc):
        raise ImportError(_BROKEN_INSTALL.format(error=exc)) from exc
    raise ImportError(_NOT_INSTALLED) from exc

try:
    from matplotlib.backends.backend_qtagg import (  # noqa: F401
        FigureCanvasQTAgg,
        NavigationToolbar2QT,
    )
    from matplotlib.figure import Figure  # noqa: F401
    from matplotlib.patches import Rectangle  # noqa: F401
except ImportError as exc:  # pragma: no cover
    raise ImportError(_NOT_INSTALLED) from exc

__all__ = [
    "FigureCanvasQTAgg",
    "Figure",
    "Rectangle",
    "NavigationToolbar2QT",
    "QtCore",
    "QtGui",
    "QtWidgets",
]
