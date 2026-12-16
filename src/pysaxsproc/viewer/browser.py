"""Directory / file browser panel.

Laid out after SAXSimageviewer's left-hand column, which is the shape users
already have in their fingers:

    [ current folder path ........ ] [ … ] [ ↑ ]
    +-------------------------------------------+
    | [SAXS]                                    |  <- subfolders, ~5 rows
    | [WAXS]                                    |
    | [PE]                                      |
    +-------------------------------------------+
    | sample_0001.tif                           |  <- images, takes the rest
    | sample_0002.tif                           |
    |                     ...                   |
    +-------------------------------------------+
    Sort: [ Time v ] [ ↓ ]
    [ filter ............................... ]
    [ ⟳ Update list ] [x] Auto-update (10 s)

The key behaviour, and the reason the folder list exists at all: a
measurement folder normally holds one subfolder per detector (SAXS, WAXS,
PE).  **Single-clicking a subfolder lists its images without changing the
current folder**, so switching detectors is one click and the siblings stay
on screen.  Double-clicking descends into it (making it the current folder);
``↑`` goes back up and re-selects the folder just left.

Keyboard navigation of the file list matters more than it sounds -- stepping
through a scan series one file at a time is the single most-used action in
the MATLAB viewer.
"""

from __future__ import annotations

import os

from ..io import SORT_KEYS, list_image_files, list_subdirectories
from .qtcompat import QtCore, QtWidgets

#: Rows of subfolders visible before the folder list scrolls.  Enough for the
#: usual detector set without stealing height from the file list.
FOLDER_ROWS = 5

#: Combo box labels, in SORT_KEYS order.
SORT_LABELS = {"name": "Name", "time": "Time", "size": "Size"}

#: Default order: newest file first, which is what you want while a
#: measurement is still writing frames.
DEFAULT_SORT = "time"
DEFAULT_DESCENDING = True

#: Auto-update: seconds between re-reads of the folder and file lists.
AUTO_UPDATE_INTERVAL_S = 10


class FileBrowser(QtWidgets.QWidget):
    """Folder path bar, subfolder list, image file list, sort and filter."""

    file_selected = QtCore.pyqtSignal(str)

    #: A folder chosen with Set Home Folder (File menu) or the "..." button --
    #: not one reached by clicking around.  The main window makes it home.
    folder_opened = QtCore.pyqtSignal(str)

    #: A one-line report from Update list ("3 new files"), for the status bar.
    list_updated = QtCore.pyqtSignal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._root = ""
        self._subdirectory = ""
        # Re-entrancy guard: rebuilding either list changes the current item,
        # and the resulting signals would re-enter refresh() (and, worse,
        # re-read the image from disk) if they were not suppressed.
        self._loading = False

        self._path_edit = QtWidgets.QLineEdit()
        self._path_edit.setPlaceholderText("No folder selected")
        self._path_edit.setToolTip("Current folder — type or paste a path and press Enter")
        self._path_edit.returnPressed.connect(self._on_path_entered)

        browse_button = QtWidgets.QToolButton()
        browse_button.setText("…")
        browse_button.setToolTip("Choose folder")
        browse_button.clicked.connect(self.choose_directory)

        up_button = QtWidgets.QToolButton()
        up_button.setText("↑")
        up_button.setToolTip("Up one level")
        up_button.clicked.connect(self.go_up)

        self._folders = QtWidgets.QListWidget()
        self._folders.setToolTip(
            "Subfolders — click to list its images, double-click to enter it"
        )
        self._folders.currentItemChanged.connect(self._on_folder_changed)
        self._folders.itemDoubleClicked.connect(self._on_folder_activated)
        self._folders.setMinimumHeight(self._row_height() * 2)

        self._files = QtWidgets.QListWidget()
        self._files.setMinimumHeight(self._row_height() * 4)
        self._files.currentItemChanged.connect(self._on_file_changed)

        self._sort = QtWidgets.QComboBox()
        for key in SORT_KEYS:
            self._sort.addItem(SORT_LABELS[key], key)
        self._sort.setToolTip("Sort files by")
        self._sort.setCurrentIndex(self._sort.findData(DEFAULT_SORT))
        self._sort.currentIndexChanged.connect(self.refresh_files)

        self._reverse = QtWidgets.QToolButton()
        self._reverse.setCheckable(True)
        self._reverse.setChecked(DEFAULT_DESCENDING)
        self._show_direction(DEFAULT_DESCENDING)
        self._reverse.toggled.connect(self._on_reverse_toggled)

        self._filter = QtWidgets.QLineEdit()
        self._filter.setPlaceholderText("Filter (substring)")
        self._filter.setClearButtonEnabled(True)
        self._filter.textChanged.connect(self.refresh_files)

        self.update_button = QtWidgets.QPushButton("Update list")
        self.update_button.setIcon(
            self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_BrowserReload)
        )
        self.update_button.setToolTip("Re-read the folder for new subfolders and image files")
        self.update_button.clicked.connect(self.update_list)

        self.auto_update_check = QtWidgets.QCheckBox(f"Auto-update ({AUTO_UPDATE_INTERVAL_S} s)")
        self.auto_update_check.setToolTip(
            f"Update the list every {AUTO_UPDATE_INTERVAL_S} s while a measurement is running"
        )
        self.auto_update_check.toggled.connect(self._on_auto_update)
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setInterval(AUTO_UPDATE_INTERVAL_S * 1000)
        self._auto_timer.timeout.connect(lambda: self.update_list(quiet=True))

        path_row = QtWidgets.QHBoxLayout()
        path_row.setSpacing(2)
        path_row.addWidget(self._path_edit, stretch=1)
        path_row.addWidget(browse_button)
        path_row.addWidget(up_button)

        sort_row = QtWidgets.QHBoxLayout()
        sort_row.setSpacing(4)
        sort_row.addWidget(QtWidgets.QLabel("Sort:"))
        sort_row.addWidget(self._sort, stretch=1)
        sort_row.addWidget(self._reverse)

        # A splitter rather than a fixed height: FOLDER_ROWS is a sensible
        # default, not a rule, and someone browsing a folder with twenty
        # subfolders should be able to drag it taller.
        self._splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.addWidget(self._folders)
        self._splitter.addWidget(self._files)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([self._folder_default_height(), 400])

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addLayout(path_row)
        layout.addWidget(self._splitter, stretch=1)
        layout.addLayout(sort_row)
        layout.addWidget(self._filter)
        update_row = QtWidgets.QHBoxLayout()
        update_row.setSpacing(4)
        update_row.addWidget(self.update_button)
        update_row.addWidget(self.auto_update_check)
        update_row.addStretch(1)
        layout.addLayout(update_row)

    # -- geometry helpers --------------------------------------------------

    def _row_height(self) -> int:
        """Approximate height of one list row, from the current font."""
        return self.fontMetrics().height() + 4

    def _folder_default_height(self) -> int:
        return self._row_height() * FOLDER_ROWS + 2 * self._folders.frameWidth() + 4

    # -- public API --------------------------------------------------------

    @property
    def directory(self) -> str:
        """The folder whose images are listed (root, or the selected subfolder)."""
        if self._subdirectory:
            return os.path.join(self._root, self._subdirectory)
        return self._root

    @property
    def root(self) -> str:
        """The folder shown in the path bar."""
        return self._root

    def set_directory(self, directory: str) -> None:
        """Show ``directory``'s images, with its siblings in the folder list.

        The path bar is set to the *parent*, and ``directory`` is selected in
        the folder list, so the neighbouring detector folders are immediately
        visible and one click away.  At a filesystem root (no distinct
        parent) it becomes the root itself.
        """
        directory = os.path.normpath(directory) if directory else ""
        parent = os.path.dirname(directory)
        if parent and parent != directory and os.path.isdir(parent):
            self._set_location(parent, os.path.basename(directory))
        else:
            self._set_location(directory, "")

    def set_root(self, directory: str) -> None:
        """Make ``directory`` the current folder, with no subfolder selected."""
        self._set_location(os.path.normpath(directory) if directory else "", "")

    def choose_directory(self) -> None:
        """Browse to a folder, which becomes the current folder.

        ``set_root``, not ``set_directory``: a folder picked deliberately is
        usually the measurement folder, and the point is to see SAXS / WAXS /
        PE in the folder list.  ``set_directory`` is for the other case --
        arriving at a folder via a file inside it.
        """
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Set home folder", self.directory or os.path.expanduser("~")
        )
        if directory:
            self.set_root(directory)
            self.folder_opened.emit(self.directory)

    def go_up(self) -> None:
        """Move the path bar up one level, keeping the folder just left selected."""
        if not self._root:
            return
        if self._subdirectory:
            # Already one level down in effect: just deselect the subfolder.
            self._set_location(self._root, "")
            return
        parent = os.path.dirname(self._root)
        if parent and parent != self._root:
            self._set_location(parent, os.path.basename(self._root))

    def refresh(self) -> None:
        """Re-read both lists."""
        self._refresh_folders()
        self.refresh_files()

    def update_list(self, quiet: bool = False) -> int:
        """Re-read both lists (Update list button / auto-update timer).

        Keeps the selected subfolder and file.  Returns the number of new
        image files and reports it through ``list_updated`` -- unless
        ``quiet`` and nothing changed, so the timer does not spam the status
        bar every few seconds.
        """
        if not self._root:
            if not quiet:
                self.list_updated.emit("No folder to update.")
            return 0
        before = set(self.file_names())
        self.refresh()
        new = len(set(self.file_names()) - before)
        if new:
            self.list_updated.emit(f"{new} new file{'s' if new != 1 else ''}.")
        elif not quiet:
            self.list_updated.emit("No new files.")
        return new

    def file_names(self) -> list[str]:
        """The names in the file list, top to bottom."""
        return [self._files.item(row).text() for row in range(self._files.count())]

    def refresh_files(self) -> None:
        """Re-read the file list, preserving the current selection if possible."""
        current = self._files.currentItem()
        previous = current.text() if current else None

        names = list_image_files(
            self.directory,
            sort_by=self._sort.currentData() or "name",
            reverse=self._reverse.isChecked(),
        )
        needle = self._filter.text().strip().lower()
        if needle:
            names = [name for name in names if needle in name.lower()]
        if names == self.file_names():
            # Nothing changed (the usual auto-update): leave the list alone
            # so the scroll position and selection are not disturbed.
            return

        # The selection must be restored *inside* the blocked region.  Doing
        # it after unblocking makes currentItemChanged fire (clear() had set
        # the current item to None), which re-reads the image from disk on
        # every keystroke in the filter box.
        self._files.blockSignals(True)
        self._files.clear()
        self._files.addItems(names)
        if previous in names:
            self._files.setCurrentRow(names.index(previous))
        self._files.blockSignals(False)

    def select_path(self, path: str) -> None:
        """Point the browser at ``path``'s folder and highlight the file."""
        directory, filename = os.path.split(path)
        if directory and os.path.normpath(directory) != os.path.normpath(
            self.directory or "."
        ):
            self.set_directory(directory)
        matches = self._files.findItems(filename, QtCore.Qt.MatchFlag.MatchExactly)
        if matches:
            self._files.setCurrentItem(matches[0])

    def step(self, delta: int) -> None:
        """Move the file selection by ``delta`` rows, clamped to the list."""
        count = self._files.count()
        if count == 0:
            return
        row = max(0, min(self._files.currentRow() + delta, count - 1))
        self._files.setCurrentRow(row)

    # -- internals ---------------------------------------------------------

    def _set_location(self, root: str, subdirectory: str) -> None:
        if root == self._root and subdirectory == self._subdirectory:
            return
        self._root = root
        self._subdirectory = subdirectory
        self._path_edit.setText(root)
        self._path_edit.setToolTip(root)
        self._refresh_folders()
        self.refresh_files()

    def _refresh_folders(self) -> None:
        """Rebuild the subfolder list and re-select the active subfolder."""
        names = list_subdirectories(self._root)
        shown = [
            self._folders.item(row).data(QtCore.Qt.ItemDataRole.UserRole)
            for row in range(self._folders.count())
        ]
        if names == shown:
            return
        self._loading = True
        try:
            self._folders.clear()
            for name in names:
                # MATLAB brackets folder names; keep that, but carry the real
                # name in the item data so the display string stays cosmetic.
                item = QtWidgets.QListWidgetItem(f"[{name}]")
                item.setData(QtCore.Qt.ItemDataRole.UserRole, name)
                self._folders.addItem(item)
            if self._subdirectory in names:
                self._folders.setCurrentRow(names.index(self._subdirectory))
            else:
                self._folders.setCurrentItem(None)
        finally:
            self._loading = False

    # -- events ------------------------------------------------------------

    def _on_path_entered(self) -> None:
        text = self._path_edit.text().strip()
        if os.path.isdir(text):
            self.set_root(text)
        else:
            # Put the valid path back rather than leaving a typo on screen.
            self._path_edit.setText(self._root)

    def _on_folder_changed(self, current, _previous) -> None:
        if self._loading:
            return
        name = current.data(QtCore.Qt.ItemDataRole.UserRole) if current else ""
        self._subdirectory = name or ""
        self.refresh_files()

    def _on_folder_activated(self, item) -> None:
        """Double-click: descend, making the clicked folder the current one."""
        name = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if name:
            self.set_root(os.path.join(self._root, name))

    def _show_direction(self, descending: bool) -> None:
        self._reverse.setText("↓" if descending else "↑")
        self._reverse.setToolTip(
            "Descending (newest/largest first) — click for ascending"
            if descending
            else "Ascending — click for descending (newest/largest first)"
        )

    def _on_reverse_toggled(self, checked: bool) -> None:
        self._show_direction(checked)
        self.refresh_files()

    def _on_auto_update(self, on: bool) -> None:
        if on:
            self._auto_timer.start()
        else:
            self._auto_timer.stop()

    def _on_file_changed(self, current, _previous) -> None:
        if current is None or not self.directory:
            return
        self.file_selected.emit(os.path.join(self.directory, current.text()))
