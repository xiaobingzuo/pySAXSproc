"""pySAXSproc main window.

One window, one :class:`~pysaxsproc.model.session.Session`, seven tabs --
Image Viewer (Phase 1), Calibration (Phase 2), Mask and 2D→1D (Phase 3), 1D Process
(Phase 4), Background Subtraction (Phase 5), 1D Batch Process (Phase 6).

Keeping them in one application is the whole point of the rewrite: in MATLAB
they were separate apps (SAXSimageviewer, detQCalib, maskmaker, qCalibration,
SAXSLee, SWAXSmerge, bioSAXSmatV4)
that passed state through base-workspace variables, which is where most of
the toolkit's surprises came from.
"""

from __future__ import annotations

import os
import sys

from .batch.panel import BatchPanel
from .calibration.panel import CalibrationPanel
from .conversion.mask_panel import MaskPanel
from .conversion.panel import ConversionPanel
from .model.session import Session
from .oned.panel import OneDPanel
from .oned.subtract_panel import SubtractPanel
from .viewer.panel import ViewerPanel
from .viewer.qtcompat import QtCore, QtGui, QtWidgets

APP_NAME = "pySAXSproc"

#: Environment variable naming an alternative settings file (used by the
#: tests, so they never read or overwrite the user's real settings).
SETTINGS_ENV = "PYSAXSPROC_SETTINGS"
HOME_KEY = "home_directory"
#: Default GUI font size (points) for every widget.
FONT_POINT_SIZE = 10
#: Text colour of every push button and tool button, so the function buttons
#: stand out from labels and fields (user request, 2026-12-14).  Disabled
#: buttons stay grey, so blue also means "can be clicked now".  The labels are
#: bold too (user request, 2026-12-16).
BUTTON_TEXT_COLOUR = "#0047b3"
BUTTON_DISABLED_COLOUR = "#9a9a9a"
BUTTON_STYLE = (
    f"QPushButton, QToolButton {{ color: {BUTTON_TEXT_COLOUR}; font-weight: bold; }}"
    f"QPushButton:disabled, QToolButton:disabled {{ color: {BUTTON_DISABLED_COLOUR}; }}"
)


def app_settings() -> QtCore.QSettings:
    """The persistent settings: an .ini file, not the registry, so it can be
    read and edited -- on Windows, pySAXSproc.ini in %APPDATA%/pySAXSproc."""
    path = os.environ.get(SETTINGS_ENV)
    if path:
        return QtCore.QSettings(path, QtCore.QSettings.Format.IniFormat)
    return QtCore.QSettings(QtCore.QSettings.Format.IniFormat,
                            QtCore.QSettings.Scope.UserScope, APP_NAME, APP_NAME)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, session: Session | None = None) -> None:
        super().__init__()
        self.session = session or Session()

        self.setWindowTitle(APP_NAME)
        self.resize(1320, 860)
        self.settings = app_settings()

        self.viewer = ViewerPanel(self.session)
        self.viewer.status_message.connect(self._show_status)
        # "Frame index = 34/202" at the bottom right, as in SAXSimageviewer.
        self.frame_status = QtWidgets.QLabel("")

        self.calibration = CalibrationPanel(self.session)
        self.calibration.status_message.connect(self._show_status)

        self.mask = MaskPanel(self.session)
        self.mask.status_message.connect(self._show_status)

        self.conversion = ConversionPanel(self.session)
        self.conversion.status_message.connect(self._show_status)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self.viewer, "Image Viewer")
        self.tabs.addTab(self.calibration, "Calibration")
        self.tabs.addTab(self.mask, "Mask")
        self.tabs.addTab(self.conversion, "2D → 1D")

        self.oned = OneDPanel(self.session)
        self.oned.status_message.connect(self._show_status)
        self.tabs.addTab(self.oned, "1D Process")

        self.subtract = SubtractPanel(self.session)
        self.subtract.status_message.connect(self._show_status)
        self.tabs.addTab(self.subtract, "Background Subtraction")

        self.batch = BatchPanel(self.session, self.settings)
        self.batch.status_message.connect(self._show_status)
        self.tabs.addTab(self.batch, "1D Batch Process")
        self.setCentralWidget(self.tabs)

        self._build_menus()
        self.statusBar().showMessage("Ready")
        self.statusBar().addPermanentWidget(self.frame_status)
        self.viewer.frame_text.connect(self.frame_status.setText)

        # The home folder: set by File > Set Home Folder, remembered between runs.
        self.viewer.browser.folder_opened.connect(self.set_home_directory)
        saved = str(self.settings.value(HOME_KEY, "") or "")
        if saved and os.path.isdir(saved):
            self.session.home_directory = saved
            self.viewer.browser.set_root(saved)
            self.statusBar().showMessage(f"Home folder: {saved}")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        # A batch run in its worker thread must end before the window goes.
        if self.batch.worker is not None:
            self.batch.stop()
            self.batch.wait()
        super().closeEvent(event)

    def set_home_directory(self, directory: str) -> None:
        """Make ``directory`` the home folder: dialogs start there, and it is
        reopened at the next launch."""
        directory = os.path.normpath(directory)
        self.session.home_directory = directory
        self.settings.setValue(HOME_KEY, directory)
        self.settings.sync()
        self.statusBar().showMessage(f"Home folder: {directory}")

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")

        open_action = QtGui.QAction("&Open image…", self)
        open_action.setShortcut(QtGui.QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.viewer.open_file_dialog)
        file_menu.addAction(open_action)

        folder_action = QtGui.QAction("Set &Home Folder…", self)
        folder_action.setToolTip("Choose a folder: it opens in the Image Viewer's folder list, every "
                                 "file dialog starts there, and it is remembered for the next launch")
        folder_action.setStatusTip(folder_action.toolTip())
        folder_action.triggered.connect(self.viewer.browser.choose_directory)
        file_menu.addAction(folder_action)

        file_menu.addSeparator()
        quit_action = QtGui.QAction("&Quit", self)
        quit_action.setShortcut(QtGui.QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        navigate_menu = self.menuBar().addMenu("&Navigate")

        next_action = QtGui.QAction("&Next image", self)
        next_action.setShortcut("Ctrl+Right")
        next_action.triggered.connect(lambda: self.viewer.step_file(1))
        navigate_menu.addAction(next_action)

        previous_action = QtGui.QAction("&Previous image", self)
        previous_action.setShortcut("Ctrl+Left")
        previous_action.triggered.connect(lambda: self.viewer.step_file(-1))
        navigate_menu.addAction(previous_action)

        navigate_menu.addSeparator()
        next_frame_action = QtGui.QAction("Next &frame (in a stack)", self)
        next_frame_action.setShortcut("PgDown")
        next_frame_action.triggered.connect(lambda: self.viewer.step_frame(1))
        navigate_menu.addAction(next_frame_action)

        previous_frame_action = QtGui.QAction("Previous f&rame (in a stack)", self)
        previous_frame_action.setShortcut("PgUp")
        previous_frame_action.triggered.connect(lambda: self.viewer.step_frame(-1))
        navigate_menu.addAction(previous_frame_action)

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message or "Ready")


def apply_font_size(application: QtWidgets.QApplication, points: int = FONT_POINT_SIZE) -> None:
    """Use ``points`` as the default font size of the whole GUI (the family stays
    the system default).  Plots (matplotlib) keep their own font sizes."""
    font = application.font()
    font.setPointSize(points)
    application.setFont(font)


def apply_button_style(application: QtWidgets.QApplication) -> None:
    """Bold blue text on every push / tool button of the application (only the
    text colour and weight are set, so the buttons keep the platform's look)."""
    if BUTTON_STYLE not in application.styleSheet():
        application.setStyleSheet(application.styleSheet() + BUTTON_STYLE)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    application = QtWidgets.QApplication(argv)
    application.setApplicationName(APP_NAME)
    apply_font_size(application)
    apply_button_style(application)

    window = MainWindow()
    window.show()

    # A path on the command line opens straight away -- handy for scripting
    # and for "open with" associations.
    for argument in argv[1:]:
        if not argument.startswith("-"):
            window.viewer.open_path(argument)
            break

    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
