#!/usr/bin/env python3
"""Collect everything needed to diagnose a PyQt6 import failure on Windows.

Run inside the activated environment:

    python tools/diagnose_qt.py

Prints a report; paste the whole thing. It never raises -- every probe is
individually guarded, because the interesting case is the one where something
fails.
"""

from __future__ import annotations

import ctypes
import glob
import os
import platform
import sys
import traceback


def heading(text: str) -> None:
    print("\n" + "=" * 70)
    print(text)
    print("=" * 70)


def safe(label, function):
    """Run ``function``, printing its result or its exception."""
    try:
        print(f"{label}: {function()}")
    except Exception as exc:  # noqa: BLE001 - reporting tool
        print(f"{label}: FAILED -- {type(exc).__name__}: {exc}")


def file_version(path: str) -> str:
    """Windows file version resource, or '?' if unavailable."""
    if os.name != "nt":
        return "n/a (not Windows)"
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return "?"
        buffer = ctypes.create_string_buffer(size)
        ctypes.windll.version.GetFileVersionInfoW(path, 0, size, buffer)
        pointer = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ctypes.windll.version.VerQueryValueW(
            buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)
        ):
            return "?"
        # VS_FIXEDFILEINFO: dwFileVersionMS at offset 8, LS at 12.
        raw = ctypes.string_at(pointer, length.value)
        most = int.from_bytes(raw[8:12], "little")
        least = int.from_bytes(raw[12:16], "little")
        return (
            f"{most >> 16}.{most & 0xFFFF}.{least >> 16}.{least & 0xFFFF}"
        )
    except Exception as exc:  # noqa: BLE001
        return f"? ({exc})"


def main() -> int:
    heading("Interpreter")
    print("executable :", sys.executable)
    print("version    :", sys.version.replace("\n", " "))
    print("platform   :", platform.platform())
    print("machine    :", platform.machine())
    print("conda env  :", os.environ.get("CONDA_PREFIX", "<not a conda env>"))

    heading("Installed Qt-related distributions")
    try:
        from importlib.metadata import distributions

        found = False
        for dist in sorted(
            distributions(), key=lambda d: (d.metadata["Name"] or "").lower()
        ):
            name = dist.metadata["Name"] or "?"
            if any(k in name.lower() for k in ("qt", "sip", "matplotlib")):
                print(f"  {name:<24} {dist.version}")
                found = True
        if not found:
            print("  (none found)")
    except Exception:  # noqa: BLE001
        traceback.print_exc()

    heading("PyQt6 package layout")
    pyqt_dir = None
    try:
        import PyQt6  # noqa: PLC0415

        pyqt_dir = os.path.dirname(PyQt6.__file__)
        print("PyQt6 package :", pyqt_dir)
    except Exception as exc:  # noqa: BLE001
        print("Cannot even import the PyQt6 package:", exc)

    qt_bin = None
    if pyqt_dir:
        qt_bin = os.path.join(pyqt_dir, "Qt6", "bin")
        print("Qt6/bin       :", qt_bin, "(exists)" if os.path.isdir(qt_bin) else "(MISSING)")
        for name in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll"):
            path = os.path.join(qt_bin or "", name)
            if os.path.exists(path):
                print(f"  {name:<16} version {file_version(path)}")
            else:
                print(f"  {name:<16} MISSING")

        pyd = glob.glob(os.path.join(pyqt_dir, "QtCore*.pyd"))
        print("QtCore ext    :", pyd or "MISSING")

    heading("Other Qt6 DLLs visible in this environment")
    # A second Qt6Core.dll anywhere on the DLL search path is the classic
    # cause of a symbol-not-found error.
    prefix = os.environ.get("CONDA_PREFIX")
    seen = []
    for root in filter(None, [prefix]):
        for pattern in ("Library/bin/Qt6*.dll", "Library/bin/qt6*.dll", "DLLs/Qt6*.dll"):
            seen.extend(glob.glob(os.path.join(root, pattern)))
    for path in seen:
        print(f"  {path}  version {file_version(path)}")
    if not seen:
        print("  (no Qt6 DLLs outside the PyQt6 wheel)")

    heading("MSVC runtime")
    # Qt 6.8+ needs a recent VC++ 2015-2022 redistributable.  An older
    # msvcp140.dll earlier on the search path gives exactly the
    # "specified procedure could not be found" error.
    candidates = []
    if prefix:
        candidates += glob.glob(os.path.join(prefix, "**", "msvcp140*.dll"), recursive=True)
        candidates += glob.glob(os.path.join(prefix, "**", "vcruntime140*.dll"), recursive=True)
    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    for name in ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        path = os.path.join(system32, name)
        if os.path.exists(path):
            candidates.append(path)
    for path in dict.fromkeys(candidates):
        print(f"  {path}  version {file_version(path)}")
    if not candidates:
        print("  (none found)")

    heading("Loading the Qt DLLs directly")
    if qt_bin and os.path.isdir(qt_bin):
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(qt_bin)
            except Exception as exc:  # noqa: BLE001
                print("add_dll_directory failed:", exc)
        for name in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll"):
            path = os.path.join(qt_bin, name)
            if not os.path.exists(path):
                continue
            try:
                ctypes.WinDLL(path) if os.name == "nt" else ctypes.CDLL(path)
                print(f"  {name}: loaded OK")
            except OSError as exc:
                print(f"  {name}: FAILED -- {exc}")
    else:
        print("  skipped (no Qt6/bin)")

    heading("Importing PyQt6 submodules")
    for module in ("PyQt6.sip", "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets"):
        try:
            __import__(module)
            print(f"  {module}: OK")
        except Exception as exc:  # noqa: BLE001
            print(f"  {module}: FAILED -- {type(exc).__name__}: {exc}")

    heading("Qt version actually reported")
    try:
        from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR

        print("  Qt   :", QT_VERSION_STR)
        print("  PyQt :", PYQT_VERSION_STR)
    except Exception as exc:  # noqa: BLE001
        print("  unavailable:", exc)

    heading("PATH entries mentioning Qt or Library\\bin")
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if "qt" in entry.lower() or "library\\bin" in entry.lower():
            print("  ", entry)

    print("\nDone. Please paste the whole report.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
