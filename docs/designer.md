# Editing the layout in Qt Designer

The GUI layout can be edited two ways: by changing the field lists in
`tools/layout_prototype.py`, or by dragging widgets around in Qt Designer and
saving a `.ui` file into `ui/`. Both work at the same time — the prototype
takes each group from a `.ui` file if `UI_FILES` names one and the file is
present, and falls back to the field list otherwise.

All three groups now have a Designer file: `ui/geometry.ui`,
`ui/calibration.ui` and `ui/conversion.ui`. The field lists in the prototype
are kept as the fallback, so deleting a `.ui` file or emptying `UI_FILES`
still gives a working window.

## Installing Designer

PyQt6 does not ship the Designer binary. It ships `pyuic6` and
`PyQt6.uic.loadUi`, which read `.ui` files, but nothing that writes them. The
editor comes from the PySide6 package instead, and the `.ui` format is the
same for both bindings, so a file drawn with the PySide6 Designer loads fine
under PyQt6.

Install it into its own environment. PyQt6 and PySide6 each bundle a full
copy of the Qt libraries, and having both on one path is how DLL-load failures
start:

```
conda create -n designer -c conda-forge python=3.12 pyside6
conda activate designer
pyside6-designer
```

Leave the `pysaxs` environment alone — that is where the app runs.

Avoid the `pyqt6-tools` package even though it also advertises a Designer. It
has a long history of pinning an old PyQt6 version and breaking on current
Python releases.

Qt Creator, the full IDE, contains the same editor as its *Design* mode if you
would rather have that.

## The round trip

Open `ui/geometry.ui` in Designer, rearrange it, save. Then run
`python tools/layout_prototype.py` in the `pysaxs` environment and the change
is there. No code generation step — `uic.loadUi` reads the XML at startup.

Keep the top-level structure as it is: a plain `QWidget` form whose single
child is a `QGroupBox`. Designer has no "group box" form template, so the
outer `QWidget` is just a carrier; the prototype drops the whole thing into
the splitter. The outer layout has zero margins so the group box sits flush.

If Designer writes something `uic` cannot load, the prototype prints the error
and reverts that group to its field list rather than refusing to start.

## Object names are the contract

The names in Designer's object inspector are what application code will later
use to reach each widget — `self.ui.spnSDD.value()` and so on. Renaming a
widget in Designer therefore silently breaks any code that referenced the old
name, and nothing will warn you until it runs.

The convention is a three-letter kind prefix plus the parameter. Geometry has
`cmbDetector`, `txtSize`, `spnPixel`, `cmbBeamline`, `spnEnergy`,
`txtLambda`, `spnBeamX`, `spnBeamY`, `spnSDD`, `spnPitch`, `btnLoadSetup`
and `btnCheckImage`. Calibration has `cmbStandard`, `chkUseMask`,
`txtMaskFile`, `tblRings`, `chkRefineX`/`spnRefineX` and the matching Y, SDD
and pitch pairs, `spnBand`, `spnRpeak`, `btnDrawRings`, `btnRefinePeaks`,
`btnClearDrawing`, `chkAutoUpdateRings` and `lblStatus`. Labels are `lbl*`.
Adding a widget is free; renaming one is a change worth being deliberate
about.

Conversion groups its names by section: `chkPixelMask`, `txtPixelMaskFile`,
`spnQDetLo`/`spnQDetHi` and friends in Maps; `spnOffset`, `spnThickness`,
`spnTransmission`, `spnScale`, `cmbI0` and the correction check boxes;
`radAve`/`radAveraged`/`radSelected` and `txtOutputDir` in Output;
`radQPixel` through `radQCombLog` plus the dQ spin boxes in Q array; and
`cmbCalibrant`, `cmbAbsIntStd`, `cmbQStandard`, `spnFitQLo`/`spnFitQHi`,
`txtAbsIntCoeff` in Absolute intensity.

`tblRings` is special: the `.ui` file declares the three columns but no rows,
and the prototype fills it from `CALIBRATION_RINGS` after loading. Keep that
object name or the ring list comes up empty — the console says so when it
happens. Its height comes from Designer in this case, not from
`CALIBRATION_RING_ROWS_VISIBLE`.

With `PRINT_UI_NAMES = True` the prototype prints every object name it found
on startup, so you can see the list change as you edit.

## What does not come from the .ui file

The window shell — the four-column splitter, the toolbar, the scroll area
around Conversion, the process buttons — stays in Python. Splitter sizes come
from `WIDTHS` in the prototype, not from Designer, because a fixed width on a
splitter child freezes the divider. Inside a group, set widths in Designer
freely.

Conversion is deliberately different: its form has **no layout at all**. The
five group boxes sit at absolute positions, so in Designer you can drag them
anywhere and resize them by their corner handles, which is not possible for a
widget inside a layout. Each group keeps its own internal grid, so the fields
within a group still arrange themselves and the group's contents follow when
you resize it.

The cost of free-form is that nothing adapts. The form has a fixed drawn size
(500 px wide to match the panel), group boxes do not reflow when the window
changes, and two groups can overlap without Designer objecting. Because of
that the prototype puts a free-form Conversion into the scroll area with
`setWidgetResizable(False)`, so the widget keeps its drawn size and the
scroll area scrolls instead of stretching it. The check is automatic — if the
form has a layout the old resizable behaviour comes back — so you can
experiment either way.

Keep the form's own width near the panel width in `WIDTHS`, or the panel
grows a horizontal scrollbar. If you want a group wider than about 230 px,
widen the panel too.

The "Print widths" toolbar button still reports the current splitter sizes in
a form you can paste back into `WIDTHS`.

## Converting another group

Copy an existing file to `ui/<name>.ui`, open it in Designer, replace the
contents, then add a line to `UI_FILES` in the prototype and a matching
branch in `Prototype._make_panel`. Both current groups are direct children of
the inner splitter, so neither sets a fixed width.

## Honest caveat

`geometry.ui` and `calibration.ui` were written by hand and have since been
opened and re-saved by Designer, so they are known good. `conversion.ui` was
generated from a field spec and validated structurally — well-formed XML,
stock Qt widget classes only, unique object names, no overlapping grid
cells, contiguous grid rows, exactly one child per `<item>`, radio buttons
parented to the right group box for auto-exclusivity, and every tag,
attribute and property name checked against the set that Designer itself
emitted into the other two files.

That last check exists because the first attempt failed to open: it put
`notr="true"` on a `<property>` element, where it belongs on the `<string>`
inside it. Structural validity is not the same as schema validity, so when a
`.ui` file is produced outside Designer, diffing its vocabulary against a
Designer-saved file is the check that actually catches things. If the first load complains, the error text
will name the offending element and it is a quick fix.
