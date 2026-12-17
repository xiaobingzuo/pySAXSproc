# pySAXSproc

A Python rewrite of a three-part MATLAB toolkit used at APS/synchrotron beamlines to turn
raw 2-D X-ray scattering detector images into calibrated 1-D I(Q) curves. This project
consolidates three separate legacy MATLAB programs into **one integrated PyQt6
application** that shares a single in-memory data model across viewing, calibration, and
conversion.

This is a **fresh Python implementation**, not a direct transliteration of the MATLAB
code. An earlier partial port (`CMS_SAXS/pySAXSprocess/qCalibration.py`) exists in the
MATLAB source tree but was intentionally **not** used as a starting point — see
`PROGRESS.md` for why and what from it (if anything) might still be worth reusing.

## Source MATLAB programs being replaced

All three live under `../CMS_SAXS/` and `../SAXSimagviewer/` (siblings of this folder).
Plain-text exports of the two `.mlapp` files are at `../detQCalib.txt` and
`../qCalibration.txt` for easy reading (MATLAB App Designer `.mlapp` files are zipped
binary containers; the `.txt` files are the extracted code-behind).

1. **`SAXSimageviewer.m`** (`SAXSimagviewer/Imageviewer/`, ~5900 lines) — visualizes 2-D
   detector images (TIFF and HDF5, including APS 12-ID and NSLS-II LiX conventions),
   with log/linear scaling, pixel-value readout, q/angle coordinate overlays, line cuts,
   masking, and live beamline monitoring.
2. **`detQCalib.mlapp`** (`CMS_SAXS/`) — detector geometry calibration: fits beam
   center, sample-to-detector distance (SDD), and detector yaw/tilt from a calibration
   standard's diffraction rings (e.g. silver behenate).
3. **`qCalibration.mlapp`** (`CMS_SAXS/`) — consumes the geometry calibration and
   converts raw 2-D images into 1-D I(Q) curves: builds pixel→Q maps, applies masks
   (bad-pixel / sector / arbitrary ROI), does azimuthal/radial averaging, applies
   absolute-intensity calibration (water or glassy carbon standard), and batch-processes
   files to `.dat` output.

Later phases also replace **SAXSLee** and **SWAXSmerge** (`../SAXSLee/`, `../CMS_SAXS/`;
1-D averaging and SAXS/WAXS merging) and the batch part of **bioSAXSmatV4**
(`../bioSAXSproc/`; outlier rejection, buffer subtraction, Guinier/P(r) via ATSAS and a
Word report).

In the MATLAB world these are three separate GUI apps that stay in sync at runtime by
sharing MATLAB base-workspace variables (`SAXSimageviewerhandle`, `qCalData`) — a pattern
that doesn't translate to Python. See "Architecture" below for the replacement.

## Why one integrated app

The three MATLAB apps are tightly coupled in practice (calibration apps read the live
image from the viewer; the viewer pushes fitted beam centers into the calibration app).
Rather than reproduce that fragile cross-process coupling, pySAXSproc is planned as
**one PyQt6 application with three panels/tabs** (Viewer, Geometry Calibration, Q
Conversion) that all read/write a single shared Python data model held in memory. This
was an explicit decision — see the architecture decision log in `PROGRESS.md`.

## Current status

> **Related programs (2026-12-04):** the 1-D tabs were also copied into
> **`../pyBioSAXSmat`** (BioSAXS: SEC-SAXS and TR-SAXS to come) and the Image Viewer
> into **`../pySAXSImageProc`** (GISAXS/GIWAXS, 2-D SAXS and rheo-SAXS to come). Both
> are independent copies, developed separately from here.

**Phases 1–6 are implemented.** The app has seven tabs: Image Viewer, Calibration,
Mask, 2D → 1D, 1D Process (averaging and SAXS/WAXS merging), Background Subtraction and
1D Batch Process (batch SAXS/WAXS processing with ATSAS analysis and a Word report).

321 tests pass, including offscreen tests that drive the real Qt widgets. The maths is
checked against numbers MATLAB itself produced: a saved session's ring points, q map,
correction map and q-index map. The averaging matches a line-by-line transcription of
MATLAB's C code.

Not yet tried on real data: a calibrant image in the Calibration tab, a sample image
converted side by side with MATLAB, a v7.3 setup file from the lab, a `.meta` log,
and an HDF5 beamline file. `PROGRESS.md` has the full list of what is and isn't
verified.

## Architecture

```
pySAXSproc/
├── README.md             ← you are here
├── PROGRESS.md           ← status, roadmap, decisions, changelog (READ THIS FIRST when resuming work)
├── requirements.txt
├── run_pysaxsproc.py     ← launcher that works without installing the package
├── src/pysaxsproc/
│   ├── model/            ← shared data model (replaces MATLAB `saxs`/`qCalData` struct)
│   │   ├── constants.py  ← detector presets, calibrant standards, physics constants
│   │   ├── geometry.py   ← ScatteringGeometry, ImageOperation, MATLAB field mapping
│   │   └── session.py    ← Session: the one shared state object, with change notification
│   ├── io/               ← image loading
│   │   ├── beamline.py   ← HDF5 layout sniffing (12-ID / LiX / dp), behind a testable Protocol
│   │   ├── hdf5.py       ← h5py reader + beamline metadata keys
│   │   ├── images.py     ← TIFF and generic images; mask reading
│   │   ├── loader.py     ← load_image(), orientation handling, folder listing
│   │   └── matfile.py    ← reads MATLAB saxs/waxs/laxs setup .mat files
│   ├── viewer/           ← Phase 1 GUI
│   │   ├── scaling.py    ← Qt-free: intensity scaling and percentile colour limits
│   │   ├── interaction.py← Qt-free: pan/zoom/click-vs-drag arithmetic
│   │   ├── canvas.py     ← matplotlib image canvas, zoom/pan, pixel readout
│   │   ├── browser.py    ← folder + file list
│   │   └── panel.py      ← the Image Viewer tab
│   ├── calibration/      ← Phase 2 GUI
│   │   ├── tilt.py       ← Qt-free: tilted-detector model, ring prediction, q at a pixel
│   │   ├── peaks.py      ← Qt-free: radial-slice Gaussian peak search (fitSliceGauss)
│   │   ├── fit.py        ← Qt-free: bounded fit of beam centre / SDD / yaw
│   │   └── panel.py      ← the Calibration tab
│   ├── oned/             ← Phase 4: 1-D averaging and SAXS/WAXS merging
│   │   ├── logfile.py    ← Qt-free: Log files, S/W/P file names, measurements, folders
│   │   ├── curves.py     ← Qt-free: read, average (SAXSLee), write .avg
│   │   ├── merge.py      ← Qt-free: SAXS/WAXS merge (SWAXSmerge)
│   │   ├── subtract.py   ← Qt-free: background subtraction, _bsub.dat output (Phase 5)
│   │   ├── panel.py      ← the 1D Process tab
│   │   └── subtract_panel.py ← the Background Subtraction tab
│   ├── batch/            ← Phase 6: batch processing (bioSAXSmatV4)
│   │   ├── serials.py    ← Qt-free: serial1 sequences, finding the shots of a serial
│   │   ├── outliers.py   ← Qt-free: outlier shots, radiation-damage trend
│   │   ├── atsas.py      ← Qt-free: running autorg / datgnom, reading GNOM output
│   │   ├── figures.py    ← Qt-free: the batch figures (PNG)
│   │   ├── pipeline.py   ← Qt-free: the batch run, logs, summary table
│   │   ├── report.py     ← Qt-free: the Word report
│   │   └── panel.py      ← the 1D Batch Process tab
│   ├── conversion/       ← Phase 3: masks and 2D → 1D
│   │   ├── qbins.py      ← Qt-free: the five q-spacing modes
│   │   ├── maps.py       ← Qt-free: q map, correction map, q-index map, sector
│   │   ├── integrate.py  ← Qt-free: azimuthal averaging (circularavgnew2c) + scaling
│   │   ├── masks.py      ← Qt-free: selections, threshold, mask edits, BMP output
│   │   ├── metadata.py   ← Qt-free: It / I0 / energy from .meta logs or HDF5 headers
│   │   ├── plan.py       ← Qt-free: cached maps for one detector
│   │   ├── run.py        ← Qt-free: convert images, write .dat files
│   │   ├── setupfile.py  ← Qt-free: qCalibration-compatible setup .mat
│   │   ├── maps_view.py  ← Qt-free: panels for the Show maps window
│   │   ├── maps_window.py← the Show maps window
│   │   ├── mask_panel.py ← the Mask tab
│   │   └── panel.py      ← the 2D → 1D tab
│   └── app.py            ← main window tying the panels together
├── testdata/             ← synthetic test image + MATLAB reference fixture
├── tools/                ← diagnose_qt.py, make_matlab_reference.py, measure_gain.py
└── tests/                ← 321 tests; python -I -m unittest discover -s tests
```

`model/`, `io/`, `viewer/scaling.py`, and everything in `calibration/` and
`conversion/` except the `*panel.py` files deliberately never import Qt. That keeps
scripted headless reduction possible and the error-prone maths unit-testable.

Build order (per project decision): **Viewer → Calibration → Conversion**, because the
viewer's image-loading and display code is a dependency of the other two panels, and
because it's independently useful/testable before calibration math is in place.

## Data model (replaces the MATLAB `saxs` / `qCalData` structs)

Both MATLAB apps pass state around through a loosely-typed struct (`saxs` in the viewer,
`qCalData.scatt` in the calibration apps — same field names, different variable name).
pySAXSproc will represent this as explicit Python dataclasses in `src/pysaxsproc/model/`,
so the three panels share one object instead of simulating MATLAB's global-workspace
coupling. Field-name compatibility with existing `.mat` calibration files saved by the
MATLAB apps (`saxs`/`waxs`/`laxs` variable names, depending on detector) is a design
goal — see `PROGRESS.md` for the full field inventory extracted from the MATLAB source.

## Installation and running

With conda (preferred — the compiled packages come from conda-forge):

```bash
cd pySAXSproc
conda env create -f environment.yml
conda activate pysaxs
python run_pysaxsproc.py             # launch the GUI
python run_pysaxsproc.py image.tif   # ...with a file already open
```

`environment.yml` installs PyQt6 from pip on purpose: conda-forge's Qt6
packages and the PyQt6 pip wheels each bundle their own Qt libraries, and
having both in one environment causes "could not load the Qt platform plugin"
failures. Everything else comes from conda-forge.

With plain pip instead:

```bash
pip install -r requirements.txt
python run_pysaxsproc.py
```

Run the tests with:

```bash
python -I -m unittest discover -s tests
```

### Font size

The whole GUI uses a 10-point font (the system's font family). To change it, edit
`FONT_POINT_SIZE` in `src/pysaxsproc/app.py`. Plot labels keep their own sizes.

**Button colour.** Every button's text is **bold and blue**, so the function buttons stand out
from labels and fields. A greyed-out button can't be used right now (for example
*Stop plotting* while nothing is plotting). On the Mask tab, the selected tool or
selection mode is white on a blue background. The colours are `BUTTON_TEXT_COLOUR`
and `BUTTON_DISABLED_COLOUR` in `src/pysaxsproc/app.py`.

### Home folder

**File › Set Home Folder…**, or the `…` button above the folder list, makes the chosen
folder the **home folder**:
- every load and save dialog starts there: images, masks, setup files, 1-D data,
  output folders;
- it is remembered, and the next launch opens on it.

Clicking around in the folder list doesn't change it; only Set Home Folder (or the `…` button) does. The
setting is stored in a small text file, `pySAXSproc.ini` in `%APPDATA%\pySAXSproc`
on Windows. If the folder no longer exists, it's ignored. Before any folder is
opened, dialogs start in the image's folder, or your user folder, never the folder
the program was started from.

### Image Viewer

The left column follows the layout of the MATLAB viewer: a path bar with a `…` (browse)
and `↑` (up one level) button, a short list of **subfolders**, a tall list of **image
files**, then the sort and filter controls.

A measurement folder usually holds one subfolder per detector (SAXS, WAXS, PE), so the
two lists split that work:

- **Single-click a subfolder** to list its images, *without* leaving the current folder —
  the sibling detector folders stay on screen, so switching between them is one click.
- **Double-click a subfolder** to descend into it (it becomes the current folder); `↑`
  goes back up and re-selects the folder you just left.
- The path bar is editable: paste a path and press Enter.

Files can be sorted by **Name**, **Time**, or **Size**, and the `↑`/`↓` button next to
the sort box flips the direction. The default is **Time, descending**: the newest frame is
at the top, which is what you want while data is still arriving. The filter box below takes a
substring. Sorting and filtering preserve the current selection where they can.

**Update list** re-reads the folder for new subfolders and image files (the status bar
says how many are new), keeping the selected subfolder and file. Tick **Auto-update (10 s)**
to do this every 10 seconds during a measurement; it only reports when something new
appears, and leaves the list untouched (scroll position included) when nothing changed.

Open a single file with Ctrl+O; the browser follows it, selecting its folder in the
subfolder list. Ctrl+← / Ctrl+→ step through a scan series. The right-hand
panel sets the intensity scale (linear / log / sqrt), the colormap, and the colour
limits.

The viewer opens on **log scale with Min 0 and Max 5** — the limits are in the units of
the scaled image, so that is 1 to 100 000 counts. They stay put as you load files, which
is what makes a scan series comparable frame to frame. Tick **Auto (per image)** to
recompute them from each image instead, or press **Auto scale now** for a one-shot fit;
both use the 1st and 99.5th percentiles of the non-zero pixels, which keeps the direct
beam and hot pixels from washing out the pattern. Changing the scale while Auto is off
leaves your limits alone, so switching log → linear will look dark until you rescale.
**Zoom, pan and full image** work the same on every image page (Image Viewer,
Calibration, Mask, 2D → 1D). The cursor readout, `(x, y) = (…)   [value]`, sits at the top
right of the bar, so the buttons stay put while you move the mouse:

| | Mouse | Buttons (beside the toolbar) | Keys (click the image first) |
|---|---|---|---|
| Zoom in / out | scroll wheel, about the cursor | **＋** / **－** | **+** / **−** |
| Zoom to a region | drag a box with the left button | | |
| Pan | drag with the right *or* middle button | | arrow keys |
| Full image | middle-click | **Full** (or the toolbar's Home) | **F** or Home |
| Previous view | | **Back** | Backspace |

Zooming out — with the wheel, **－** or **−** — stops at the full image, so you can't
lose the image by zooming out too far. A plain left *click* (no drag) picks a pixel
rather than zooming — that is how a beam centre gets set, and how the mask tools
draw — so the two are told apart on release by whether the pointer moved more than a
few pixels. The ⓘ next to the buttons lists all of this.

The matplotlib toolbar's own zoom (magnifier) and pan (hand) modes still work. While
one is on it owns the mouse, so clicks don't pick pixels or draw. **Esc**, or any of the
Full / ＋ / － / Back buttons, switches it off.

**Setup Geometry** (right-hand panel, below Corrections) works like SAXSimageviewer's
Plugin › Experiment Setup. **Load setup file…** reads a MATLAB setup `.mat`, either a
qCalibration / pySAXSproc setup (`BeamXY`, `SDD`, `yaw`, `eng`, `pSize`) or an Experiment
Setup file (`center`, `xeng`, `psize`, `ai`). It then shows **BeamX, BeamY** (1-based
pixels), **SDD** (mm), **Yaw** (°), **Alpha_i** (°, the GISAXS incidence angle; 0 if the
file has none), **Energy** (keV) and **Pixel size** (mm). The values are read-only until you
tick **Edit values**. A change takes effect when you press Enter or leave the field. These
values are the program's one shared geometry, so the Calibration and 2D → 1D tabs use your
edits too, and a setup loaded or fitted there shows up here.

Once a setup is loaded (or the geometry is calibrated or edited), the image gets **q_y on
the bottom axis and q_z on the left**, with the pixel numbers moved to the top and right.
Untick **Show qy, qz axes** for pixel numbers only. A detector's nominal values, filled in
when an image of a known size opens, don't count as a setup. Unlike MATLAB's linear
`pxQ` scale, the axes are exact for the tilted detector. They agree with the cursor's q readout
at wide angles, and α_i shifts q_z as in GISAXS: q_z = k (sin(ψ − α_i) + sin α_i), where ψ is
the angle above the direct beam, so q_z = 0 at the direct beam and 2k sin α_i at the
specular spot. q_y is read along the row through the beam centre and q_z along its column.
Saved setup files now include `ai`.

The file name is shown above the image, with the frame number appended for a stack.

The **Image zoom** group controls what happens to that zoom when the next image loads.
The four X/Y fields always show the visible region in 1-based pixels and follow every
pan and zoom, so they double as a read-out. With **Auto** (the default) each new image
opens on the full detector. With **Manual** each new image opens on the range in the
fields — zoom to a feature, click Manual, and every frame in the series is then shown
over exactly that region, which is what makes two frames comparable by eye. You can also
type a range directly. **Full range** goes back to the whole detector.

Offset
subtraction and a bad-pixel mask file can be applied from the Corrections group.

**Browsing the frames of a stack.** An HDF5 file can hold many 2-D images (an Eiger
file such as `w8_0068_00001.h5` has 202). The **frame bar** above the image steps
through them, like SAXSimageviewer's `<` `>` buttons:

- ⏮ first frame, ‹ previous, › next, ⏭ last;
- the frame number box: type a number and press Enter to jump there; `/ 202` shows the
  total;
- ▶ **Play** steps through the frames by itself, about 4 per second, and stops at the
  last; click again to pause. Opening another image stops it.
- **Page Up / Page Down** step frames too (Navigate menu; Ctrl+← / Ctrl+→ still step
  through files).

The bottom-right of the status bar shows **Frame index = 34/202**. The side panel keeps
a slider for scrubbing quickly. For a single image the bar shows 1 / 1 and its buttons
are off.

Stacks are read **one frame at a time**, when that frame is shown, and the last few
frames are kept. Opening the 202-frame file now takes milliseconds instead of 2.8 s and
4 GB of memory. A step takes about 0.2 s, mostly drawing the 2.5-megapixel image.

Coordinates in the status bar are **1-based**, matching MATLAB, so a beam centre read
off the screen can be compared directly against an existing `.mat` calibration file.
Once a beam centre is set (by the calibration, or a loaded `.mat`), the status bar also
shows **q** under the cursor. The Viewer does not mark the beam centre on the image;
the Calibration tab does.

The **Image** panel lists, for the current image:
- size, detector and beamline;
- collection time and exposure time;
- transmitted flux (It) and X-ray energy;
- beam centre and SDD, from the calibration in use *and* from the file header when
  it has them;
- user name and ESAF number.

Values come from the HDF5 header for APS 12-ID files, or from the `../Log/L<name>.meta`
log beside a TIFF. Each value says which source it came from, and fields the file
doesn't provide show "—".

### Display range on the other pages

The Calibration, Mask and 2D → 1D pages show the image like the Image Viewer does. They
open on **log scale, Min 0, Max 5** (1 to 100 000 counts). A Min/Max you type is
kept as you load further images, so frames stay comparable. **Auto scale** fits
Min/Max to the current image once.

### Calibrating the detector

The Calibration tab replaces `detQCalib`. It works on whatever image the Image Viewer has
loaded.

1. **Open a calibrant image in the Image Viewer** (silver behenate, CeO₂ …). The detector
   is recognised from the image size, which fills in its nominal beam centre and
   distance, search band, fit ranges and usual calibrant. Opening further images of
   the same detector keeps your calibration. It is not reset to the nominal values.
2. **Check the energy (13.3 keV by default) and the calibrant**. The ring q values
   are typed; their fields have no arrows. Then line the predicted rings (solid
   magenta, with the dashed search band either side) up with the real ones by editing
   Beam X/Y, SDD and Yaw. The rings follow every edit. **Pick beam centre** then a
   click on the image sets the centre directly. **Load .mat setup…** reads an existing
   MATLAB calibration as a starting point.
3. **Refine.** Peaks are searched across each band (white dots), then beam X/Y, SDD
   and yaw are fitted, each within its **± fit range**. A range of 0 holds that value
   fixed, which the SAXS presets do for yaw. The Result box shows before/after
   values, the per-ring Δq, and warns if a value stopped at its range limit.
   Slices that cross a masked pixel are skipped. By default the mask is the Mask
   tab's; **Load mask…** in the Refine box uses another file just for refining,
   such as a detector goodpix BMP. **Use Mask tab's** switches back. Skipped pixels
   are tinted magenta on the image, so a mask that doesn't fit is easy to spot.
   If weak rings are hard to see, type a narrower **Min / Max** in the Display
   box. **Auto scale** restores the automatic range.
4. **Refine again.** The second pass re-searches with the improved geometry. When the
   rings started a little outside the band, this is the pass that converges.

The fitted geometry goes straight into the shared session, so the Image Viewer and
the 2D → 1D tab use it. To keep it, save a setup file from the 2D → 1D tab.

The tilt model and the coordinate origin were checked against MATLAB's own output.
The fit's cost function is a reconstruction, because MATLAB's `tiltcircle2` exists only
as unreadable P-code. On MATLAB's saved example it reproduces the stored calibration to
within a pixel, but the "penalty" number is not comparable with MATLAB's. See
`PROGRESS.md`.

### Making a mask

The Mask tab replaces `maskmaker`. The mask it edits is *the* mask: the Image Viewer, the
Calibration tab and the 2D → 1D tab all use it. As in maskmaker, you first build a
**selection** (a sub-mask), and it changes nothing until you apply it.

1. **Select** pixels with one of:
   - **Polygon**: click the corners, then double-click or press *Close polygon*.
     Corners clicked outside the image move to the nearest point on the image edge,
     so a polygon can follow a detector edge exactly.
   - **Circle**: click the centre, then a point on the edge.
   - **Rectangle**: click two opposite corners. Outside clicks snap to the edge.
   - **Select by threshold**: pixels below or above a count. The default, counts
     below 0, picks the pixels detectors flag as dead.
   - **Load…**: a mask file's masked pixels become the selection.

   The tool buttons are white when off and blue when active. None is active at
   start, and clicking the active one again returns the mouse to pan/zoom.
   Selections add up (shown white) until applied or cleared.
2. **Add to mask** makes the selected pixels masked; **Remove from mask** makes them
   good again. Adding a loaded file is how two masks are combined. **Undo** steps
   back.
3. **Show mask** draws the mask on top of the image (masked pixels in magenta).
   **Show image** hides it without removing it. *Min / Max* and *Auto scale* set the
   colour range.
4. **Save…** writes a 1-bit BMP (non-zero = good), in display orientation, as the
   MATLAB toolkit kept masks.

### Converting 2-D images to I(q)

The 2D → 1D tab replaces `qCalibration`. Its number fields have no up/down arrows, and the mouse wheel and ↑/↓ keys don't change them. Type a value and press Enter, or click elsewhere, to apply it. It uses the geometry from the Calibration tab
and the mask from the Mask tab. Pixels that won't be used are greyed on the image.

- **q bins**: choose a spacing:
  - **Linear** or **Log**: you type the number of **Points**.
  - **Pixel**: one bin per pixel of radius.
  - **CombLinear**: up to three linear segments. Defaults dq1 0.00025, q2 0.1,
    dq2 0.0005, q3 0.35, dq3 0.001.
  - **CombLogLinear**: *log points* log-spaced from q min to q2, then linear.
    Defaults q2 0.1, log points 100, dq2 0.002, q3 0.35, dq3 0.005.
  - **3Log**: three log-spaced segments. *log points 1* from q min to q2,
    *log points 2* from q2 to q3, *log points 3* from q3 to q max. Defaults 100,
    0.1, 100, 0.5, 50, so Points = 250.

  For the segmented modes, *Points* shows the resulting count and updates as you
  edit. Each mode remembers its own values. No q value is ever repeated: segment
  boundaries appear once. If q2 or q3 lies beyond q max, the array simply ends at
  q max. *Full detector q range* follows the detector's coverage. CombLinear and
  CombLogLinear use qCalibration's parameters; 3Log is new, and MATLAB will read the
  q array from a saved setup but not the 3Log mode itself.
- **Mask**: **Load mask…** in the *Mask and sector* box reads an existing BMP/TIFF
  mask (non-zero = good, the MATLAB toolkit's format). **No mask** uses every
  pixel. It is the same mask as the Mask tab's, so you can load here and touch it up
  there, or the other way round.
- **Maps**: you never compute these by hand. From the geometry and the q bins the
  program builds three maps:
  - the **q map**;
  - the **correction map**, MATLAB's `qCMap` solid-angle correction, same formula;
  - the **q-index map**, which bin each pixel goes in, MATLAB's `qRMap`.

  They are kept in memory and rebuilt only when something they depend on changes.
  A geometry change rebuilds all three (about 2 s for an Eiger 9M). A q-bin change
  rebuilds only the q-index map (about 0.4 s). A mask or sector change rebuilds
  nothing. Converting an image then just bins it with the ready maps (about 0.3 s
  for an Eiger 9M). The *Setup* box shows whether the maps are ready, and why not
  if they aren't.
  **Show maps…** opens a window with all of them, like qCalibration's map figures.
  It shows the q map, correction map, q-index map and mask, plus two panels for
  diagnosis:
  - **Pixels used**: mask, sector and q range combined, i.e. what the averaging
    will include.
  - **Mask on image**: masked pixels in magenta over the current image. Check that
    they cover the module gaps and beamstop.

  All panels zoom together, in the same orientation as the other tabs. **Maps
  stored in a setup file…** shows what a `.mat` actually contains, from MATLAB or
  pySAXSproc, without loading it. It lists any missing map and flags maps whose
  size differs from the current image.
- **Sector average**: keep only the wedge from *From* to *To*, measured anticlockwise
  from +x on screen. Tick *Exclude the wedge instead* to drop it. The wedge edges are
  drawn on the image.
- **Intensity**: offset, valid count range, absolute-intensity coefficient, and
  *Divide by transmitted flux (It)*. It comes from the image's `.meta` log
  (`../Log/L<name>.meta`) or, failing that, its HDF5 header. The scaling is
  qCalibration's batch scaling, `I × coefficient / It × 1e-6`, so existing
  coefficients give the same absolute intensities.
- **I(q) error**: choose how the error column of the `.dat` is estimated.
  - **SEM** (default, as MATLAB's batch output): the standard error of the mean,
    from the scatter of the pixels in each q bin. Works for any detector, including
    CCD and flat panel. It counts real variation within a bin as noise, so keep bins
    narrow where I(q) is steep.
  - **Poisson**: photon-counting noise, √(raw counts in the bin) / N. Use it for
    Pilatus/Eiger raw counts. It is not thrown off by slopes or anisotropy, but it is
    wrong for detectors whose values aren't photon counts.
  - **Poisson + gain**: for integrating detectors (CCD, flat panel such as the
    PEXRpad, image plates), whose values are detector units (ADU), not photons.
    With the *Offset* set to the dark level, the error is
    √(gain · Σ(raw − offset) + N · read noise²) / N. Enter the **Gain** (ADU per
    photon) and **Read noise** (ADU rms); see *Measuring detector gain and read
    noise* below. Like Poisson, it is not thrown off by slopes or anisotropy.

  The choice is recorded in the `.dat` header and the setup file.
- **Absolute intensity calibration**: measure water or glassy carbon with the same
  setup and convert it. Pick the *Standard*, then press **From last profile**, or
  **From .dat file…** for a file converted earlier (by MATLAB or pySAXSproc).
  - **Water**: a cubic is fitted over 0.01–0.8 Å⁻¹, and the coefficient makes its
    q → 0 value equal water's 0.01632 cm⁻¹.
  - **Glassy carbon**: the curve is scaled onto the bundled APS reference curve over
    0.02–0.25 Å⁻¹.

  The q range can be changed. The coefficient is filled in for you, and the scaled
  curve and the fit or reference are plotted for comparison. If the data was already
  scaled by a coefficient, the result accounts for it, so it is always the total
  coefficient to use.
- **Convert current image** converts the image shown in the Image Viewer (every frame of
  a stack), for a quick look. It is plotted (*Plot the 1D*, on by default) and
  written to a `.dat` only if *Write .dat* is ticked (off by default).
- **Convert files…** converts any number of files and writes a `.dat` for each. The
  files are converted **oldest first**, by file modification time; files with the
  same time go in name order. The curves are not plotted unless *Plot each 1D* is
  ticked. The **Progress** box shows:
  - the count (e.g. #20 / 2000), the file name, its flux (It and I0, and whether
    they came from the `.meta` log or the HDF5 header) and exposure;
  - the time for that file, elapsed time and time remaining;
  - a log with one line per file, including failures.

  **Stop** halts after the file being converted. Output goes to an `Averaged`
  folder beside each image, unless you choose another folder.

  **Run in parallel** converts several files at once in separate worker processes.
  The results are identical to one at a time, and the profiles and log stay in
  file-time order. Measured on 24 Eiger 9M images on a 24-core PC:

  | Workers | Start-up | Per file | Speed-up |
  |---|---|---|---|
  | 1 (off) | none | 0.36 s | ×1 |
  | 4 | 3 s | 0.10 s | ×3.5 |
  | 8 | 4.5 s | 0.072 s | ×5 |
  | 12 | 6 s | 0.063 s | ×5.7 |

  Beyond about 8 workers the disk and memory, not the CPU, set the pace, so the
  default is 8 (or fewer on smaller machines). Because of the start-up cost,
  batches with fewer than 3 files per worker run one at a time, and the log says
  so. Stop cancels the files not yet started and waits for those in progress.
- **Save setup…** (any time the *Setup* box says the maps are ready) writes a `.mat` that MATLAB's qCalibration can also load, plus
  `SetupFiles/<name>_param.txt` and `<name>_mask.bmp`. It holds the geometry, mask,
  q maps, q bins and corrections. **Load setup…** reads these files and the MATLAB
  toolkit's own, in either the old (v5) or newer (v7.3) `.mat` format.

Where this deliberately differs from MATLAB, the reason is in `PROGRESS.md`. The main
differences:
- MATLAB's sector mask selected the opposite region for many angle pairs.
- Pixels outside the q range are excluded rather than added to the first bin.
- Empty q bins are not written.

### 1D Process: averaging repeated shots and merging SAXS with WAXS

The **1D Process** tab replaces the 1-D side of **SAXSLee** and **SWAXSmerge**.

**File names.** A shot's SAXS curve is `S<sample>_<serial1>_<serial2>.dat`, and its
WAXS twin is the same name starting with `W`; PE-detector shots start with `P`.
`serial1` identifies a measurement and `serial2` numbers its repeated shots.

**1. Load.**
- **Open Log…** reads the measurement Log file: one `#Z <image file> …` line per
  shot; the `#B` beamline line is shown when present.
- **Open data folder…** lists every 1-D file (`.dat`, `.avg`, `.txt`, `.csv`, `.chi`,
  `.xy`) in **any folder** you choose. For example, open `Processed` to merge the
  averaged `S….avg` curves with their `W….avg` twins. An S file and its W twin in
  the same folder appear as one entry; other files are listed on their own. Output
  still goes to the measurement's own `Processed` and `SWAXS/Merged`: when you open
  `<root>/Processed` or `<root>/SAXS/Averaged`, `<root>` is taken as the measurement
  folder. Opening a measurement folder that holds `SAXS/Averaged` (and no data files
  of its own) lists its SAXS/WAXS/PE `Averaged` files instead.

The list shows each measurement with its shots underneath, plus the date from the
Log. The *Filter* box keeps measurements whose name contains all the words you type.

**Update list** re-reads the Log file (or folder) — for a Log that is still being
written during an experiment — and adds the new measurements and shots. Everything
else stays: ticked shots, expanded measurements, the filter, the folders as you edited
them, averages and merges, and curves already read (only new files are read; a file
that was missing before is tried again). If all shots of a measurement were ticked, its
new shots are ticked too; new measurements arrive unticked. The Messages box says how
many measurements and shots are new. Tick **Auto-update (10 s)** to have this happen by
itself every 10 seconds.

**2. Folders.** The defaults are relative to the Log file's folder, and any of them
can be changed:
- input: `SAXS/Averaged`, `WAXS/Averaged`, `PE/Averaged`;
- averaged curves: `Processed`;
- merged curves: `SWAXS/Merged`.

**3. Plot and remove outliers.** Tick shots (or a whole measurement) to plot them.
Each shot gets its own colour, shared by its SAXS and WAXS curves. *Style* sets the
axes: logxy, logx, logy or linear. To remove an outlier:
- **left-click its curve** in the plot; the shot is named and selected in the list,
  then press **Untick picked**;
- or untick it in the list;

- or **right-click** on or near its curve. That unticks the shot, so its SAXS and
  WAXS curves both go.

Unticked shots leave both the plot and the average. Right-clicking an average, a
merged curve or an extra file removes it from the plot; files on disk are never
touched.

**Stop plotting.** Ticking a great many shots — especially from a network drive, or
with error bars on — can take a while. Once a plot takes more than a moment, the window
stays responsive. A line under the list shows how many curves have been read or drawn,
and **Stop plotting** (bottom of the left panel) becomes active. Stop keeps the curves
drawn so far and says how many were shown; then change the selection, and the next
change plots normally. Changing the ticks while a plot is in progress starts it again
with the new selection. (On the 357 test files with error bars, a full plot took
6.5 s; Stop pressed after 1.5 s returned straight away with 71 curves.)

Ticking or unticking a whole measurement draws the plot **once**, after all its shots
have changed. (Before, Qt's one-by-one ticking of the shots redrew the plot after each
one — 1, 2, 3 … 1000 curves.) For a 1000-shot measurement on a local disk: tick 0.9 s
(including reading the files), untick 0.08 s, untick one shot 0.4 s, where it used to
take minutes. Stop plotting also cancels a redraw that is waiting to start.

The **legend** has one entry per shot (its SAXS and WAXS curves share a colour).
Long lists use several columns and stop at 40 entries ("… and N more"). The legend
never shrinks the plot: drag it aside if it covers the curves. Mouse clicks on
curves are ignored while the toolbar's zoom or pan tool is active.

**4. Average ticked shots.** Each measurement's ticked shots are averaged, SAXS and
WAXS separately, as SAXSLee does: mean I, error √(Σσ²)/N. The results are
`Processed/S<sample>_<serial1>.avg` and `W…avg`, plotted as thick lines. Each
header holds the shots' mean It, I0, energy and exposure from their `Log/L….meta`
files, and the list of files averaged. Curves on different q points are
interpolated onto the first curve's q, and the header says so.

**5. Merge SAXS + WAXS.** As SWAXSmerge does, α·I_WAXS − β = I_SAXS is fitted by least
squares over the overlap **q1–q2**. The merged curve is SAXS below q1 and the scaled
WAXS above, with the fit's uncertainty included in the WAXS errors.
- **Default q range** sets q1 to the lowest WAXS q and q2 to the highest SAXS q.
  *Show q1/q2 lines* draws them (q1 red, q2 blue).
- **Choosing q1 and q2 while zoomed in:** zoom into the overlap with the toolbar's
  zoom tool, then type q1/q2. The lines move but the view stays put. The zoom is also
  kept through other redraws, such as after **Merge**, so you can check the merged
  curve in the overlap. The toolbar's **Home** button, or a change of *Style*,
  returns to the full view.
- **Fix β is ticked by default** (β = 0), so only the scale α is fitted. Untick it to
  fit a WAXS offset too; see the fitting tip below.
- α and β can each be fitted or fixed (**Fix α**, **Fix β**).
- **Merge ticked measurements** merges the average of each ticked measurement's
  shots, a batch when several are ticked. It writes `SWAXS/Merged/SW<…>.dat` and adds
  a line per merge to `SWAXS_merging.txt`.
- **Merge ticked shots individually** merges each ticked shot's own SAXS curve with
  its own WAXS twin, with no averaging:
  - each shot gets its own α/β fit and its own `SW<shot>.dat`, and is logged;
  - the merged curve is drawn thick in the shot's colour;
  - the result box lists every shot's α, β and the spread of α across them, a quick
    check that the shots agree;
  - shots without a WAXS file are reported and skipped.
- **Merge curves…** (the *Merge two curves…* button) lists the plotted curves.
  Selected rows are shown in dark grey; *Select all* and *Clear* help with long
  lists.
  - **Two curves selected:** they are merged with each other; the lower-q curve is
    kept below q1. They can be any curves, e.g. files added with
    **Extra files › Add files…**.
  - **More selected:** every `S…` curve is merged with its `W…` twin. Curves with no
    twin are listed and skipped.

  Results are `<lower-q name>_merged.dat`.

**Messages.** Results of averaging and merging go to the **Messages** box at the
bottom of the controls:
- each run is added below the last, under a timestamped heading;
- skipped items (no file, PE shot, no S/W twin) are shown in **orange**, failed fits
  in **red**;
- the box scrolls, its text can be selected and copied, and **Clear** empties it.

*Fitting tip:* if WAXS is nearly flat in the overlap, many (α, β) pairs fit equally
well. The merged curve is still continuous, but α and β alone mean little. Tick
**Fix β** (usually at 0) to get a meaningful scale factor.

### Background Subtraction

The **Background Subtraction** tab removes a background (buffer, solvent, empty cell) from averaged
1-D curves:

    I_sub(q) = I_sample(q) − α · I_background(q) − β

α is normally close to 1 and β close to 0 (the defaults are 1 and 0).

1. **Load samples…** — choose up to 20 sample files; they fill the empty rows in order.
2. **Background for all…** — one background for every row with a sample. Use
   **Sample for row…** / **Background for row…** to set a single row (select it first).
3. Type α and β in each row. The **Adjust α** slider changes the selected row's α
   finely between 0.8 and 1.2 (labelled every 0.1, with tick marks, exactly under the
   handle's position), and the plot follows as you drag. **Use this α and β for all
   rows** copies them to every row.
4. The plot shows, per row in its own colour: the sample (thin solid), the background
   (dashed) and the subtracted curve (thick). Untick *Sample*, *Background* or
   *Subtracted* to hide a kind. With exactly **one** row in use, tick
   **α·background** to draw α·I_bg + β (dotted) over the sample: where the sample
   is pure background the two should lie on top of each other. Click a curve to
   select its row; right-click it to take the row out of use.
5. **Save subtracted** writes `<sample>_bsub.dat` for every ticked row. By default
   each file goes next to its sample file; type or choose an **Output folder** to put
   them all elsewhere. The file header names the sample and background files (full
   paths) and gives α and β. Results, skipped rows and errors appear in **Messages**.

If the background is on a different q grid, it is linearly interpolated onto the
sample's q, and the result covers only the q range both share. Errors add in
quadrature: σ_sub = √(σ_sample² + (α·σ_bg)²).

### 1D Batch Process: processing a measurement series

The **1D Batch Process** tab processes a whole buffer/sample series in one go, as bioSAXSmatV4's
"Avg by serials" did. Shot files are named `S<sample>_<serial1>_<serial2>.dat` (SAXS)
and `W…` (WAXS); all shots with the same serial1 are one measurement.

1. **Data folder…** sets the three folders below the measurement folder:
   `SAXS/Averaged` and `WAXS/Averaged` (input) and `Processed` (results). Each can be
   changed with its **…** button. Untick *Process WAXS* for SAXS only.
2. Type the **serial1 sequence**: `1-5,8, 25-30, 12-15` and `1:5;8,25:30,12:15` both mean
   1, 2, 3, 4, 5, 8, 25, …, 30, 12, …, 15 — processed **in that order**. `a:step:b` also
   works. The line below shows how it was read. **Preview** lists each serial, its
   sample name, whether it is a background or a sample, the number of shots, and which
   background it will be subtracted with.
3. Set the outlier options (below), tick **Guinier** and **P(r)**, check the **ATSAS bin
   folder** (found automatically if possible; **Test** runs autorg; the folder is
   remembered), and choose the **Word file** name (default `myReport.doc`). Untick
   **Save figures** to save time: no PNG files are written and the report has text and
   tables only.
4. Tick **Run in parallel** (and set the number of **workers**) for long sequences. See
   below.
5. **Run batch**. The work runs in the background and the table fills in serial by
   serial. **Stop** ends the run after the current serial (in a parallel run, after the
   serials already being processed).

**Parallel processing.** Averaging a serial never needs another serial; only the
background subtraction needs the right background. So a parallel run:
1. finds the backgrounds first, by name, before processing anything;
2. averages all backgrounds in parallel, in worker processes;
3. gives each sample the background in force at its place in the sequence — the last
   background before it that averaged successfully, exactly as a one-at-a-time run
   would;
4. processes all samples in parallel: averaging, subtraction, Guinier, P(r), figures.

The table, logs, summary and report are still in sequence order, and the results are
the same as a one-at-a-time run. With fewer than 2 serials per worker it runs one at
a time, because starting the workers takes a few seconds. If the worker processes
stop unexpectedly, the remaining serials are processed one at a time and you get a
message.

Timings on 8 real serials (3 buffers, 5 samples, 45 shots each, with ATSAS):

| | One at a time | 4 workers |
|---|---|---|
| Figures saved | 16.9 s | 7.5 s |
| Figures not saved | 8.1 s | 3.9 s |

**Figures while it runs.** Below the table, the tab shows the selected serial's averaging
figure: all shots with the outliers marked, the good shots with the average, and
I(low q) against serial2 for radiation damage. The combo box switches between SAXS and
WAXS. A separate **figure window** shows the background subtraction (SAXS and WAXS) and
the Guinier, GNOM-fit and P(r) plots. It opens by itself at the first sample; close it
and it stays closed for that run, and **Figure window** reopens it. With *Follow the
latest serial while running* ticked (the default), both move to each serial as soon as
it is done. Clicking a row shows that serial.

For each serial, in order:

- **Outliers** are found and left out (see below), then the good shots are averaged:
  `Processed/S<sample>_<serial1>.avg` (and `W…avg`), with the outlier shots listed in the
  header. WAXS rejects the same shots as SAXS (they are the same exposures), unless
  *WAXS: own outlier test* is ticked.
- **Background:** a sample name containing `buf` or `bkg` (any case) is a background. It
  is used for every following serial until the next background. Every other serial is a
  sample: `I_sub = I_sample − 1.0·I_background` (α = 1, β = 0) gives
  `S<sample>_<serial1>_bsub.dat` (and WAXS). The header names both parent files and gives
  α and β. A sample with no background before it in the sequence is averaged but not
  subtracted (you get a warning).
- **SAXS samples only:** ATSAS `autorg` gives Rg and I(0) (Guinier), then `datgnom -r Rg`
  gives P(r): `…_bsub.out` (GNOM output) and `…_bsub_pr.dat` (r, P(r), error). Dmax is
  read from the GNOM output. The P(r) fit uses q from **q min = autorg's first Guinier
  point** (so points hidden by the beamstop are left out) to **q max = 0.35 Å⁻¹**
  (*P(r) q max*, changeable). With fewer than 10 points in that range, P(r) is skipped
  with an error message. The report gives the q range actually fitted.

**Outputs in the results folder:** the `.avg` and `_bsub.dat` files; figures as PNG:
`_avg.png` (all shots with outliers in red | good shots with the average in blue |
I(low q) against serial2), `_bsub.png` (sample, background, subtracted) and
`_analysis.png` (Guinier plot | GNOM fit | P(r)); `Auto_Avg.log` and `Auto_result.log`
(appended to, as in MATLAB); `<report>_summary.csv` (one row per serial: shots,
outliers, background, Rg, I(0), Dmax, damage, file names); and the **Word report**. The
report starts with the folders, the sequence and the settings and a summary table, then
gives one page per serial with its text and figures.

The report is written as `.docx`. If the name ends in `.doc`, Microsoft Word, when
installed, is used to save it in the older `.doc` format. Without Word you get the
`.docx` and a message saying so.

**An existing report is never overwritten.** Each run is added to the end of the file,
after a page break, under its own title with the date and time. A `.docx` is extended
directly; a `.doc` is extended by Word, and stays a `.doc`. If the report cannot be
added to, the existing file is left as it is and the new run goes elsewhere:

- a `.docx` that is open in Word or unreadable → a new `<name>_<date>_<time>.docx`;
- a `.doc` that is open in Word, or when Word is not available → `<name>.docx` beside it.

The Messages box says which happened. Close the report in Word before a run to keep
everything in one file.

**Outlier detection** runs in **two passes**:

1. **Severe outliers**: each shot is compared with all the others. Shots beyond the
   *severe* threshold (default 6 robust σ) are removed — for example a half-exposed
   last shot.
2. **Minor outliers**: the reference curve and the spread are worked out again from
   the remaining shots only. Shots beyond the *minor* threshold (default 4 robust σ)
   are removed too.

Here σ = 1.4826 × the median absolute deviation, which a few bad shots cannot inflate.
The second pass is needed because gross outliers shift the reference curve and widen
the spread, so shots that are only slightly off would otherwise pass. Two details,
both learned on real data (serials 24–32 of Zuo_July8_Bio, 45 shots each):

- Pass 2 also uses the robust σ. With the ordinary standard deviation, a *group* of
  moderate outliers (the last few shots as the sample runs out) inflates the spread
  and hides itself.
- Pass 2 runs once. Repeating it keeps shrinking the spread and starts removing good
  shots.

Both passes look only at q from **q1 to q2** (default 0.01–0.5 Å⁻¹). Higher thresholds
reject fewer shots. bioSAXSmatV4's own decision rule (`outlierIndex.p`) is p-coded and
could not be read, so the rule is ours. Two methods are offered:

- *Robust χ² vs median curve* (default). Each shot is compared with the point-wise
  median of the **other** shots in two ways:
  - **Scale:** the least-squares factor that best matches the shot to that median.
    This catches bubbles, beam drops and transmission changes.
  - **Shape:** the χ² left after that scaling (on a log scale, because χ² is
    skewed), over the whole range and below q = 0.1 Å⁻¹. This catches aggregation
    and shape changes.

  A shot is rejected when its scale, or a shape χ², is far from those of the other
  shots. A shape χ² must also be at least 1.2× the typical value. On simulated series:
  no clean series lost a shot without beam jitter, 15 in 200 did with 0.2 % jitter
  (10 shots), and 7 in 200 did with 45 shots. Drops of 1 % and aggregates of 2 % were
  usually found.
- *bioSAXSmat metrics* — the three measures of findCurveOutliers.m: the y2 norm, the
  Chebyshev distance and the correlation (log scale). The same two passes apply, and a
  shot flagged by any measure is rejected, as in MATLAB. The Chebyshev and correlation
  values must also be at least 1.2× the typical value. This method rejects more shots
  (27 in 200 jittered 10-shot series, 49 in 200 with 45 shots).

The averaging figure draws severe outliers in red and minor ones in orange. Messages,
the `.avg` header, `Auto_Avg.log` and the report list them separately.

With fewer than 3 shots there is no outlier test (all are averaged, with a warning).
When more than a third of the shots are rejected, you get a warning to check the data.

**Radiation damage** (*Check radiation damage*): the mean I(q) for q1 ≤ q ≤ 0.03 Å⁻¹ of
each good shot, divided by its mean, is fitted with a straight line against serial2.
A rise means aggregation; a fall means break-down. The drift counts only if it is at
least 1 % over the series. It is then classed by significance (slope ÷ its error):
2–3σ detectable, 3–5σ significant, ≥ 5σ severe. The third panel of `_avg.png` shows the
trend and the verdict.

### Measuring detector gain and read noise

Only needed for the **Poisson + gain** error model, and only once per detector and
setting. Photon-counting detectors (Pilatus, Eiger) don't need it.

**What the numbers mean.** An integrating detector reports `gain × photons + dark +
read noise`:
- **gain**: ADU per detected photon;
- **read noise**: random electronic noise per pixel per frame, in ADU rms.

A pixel's variance is therefore `gain × signal + read_noise²`, with signal in ADU
above dark. The method below is the standard *photon transfer* measurement.

**Take these images**, all with the **same exposure time** and detector settings:

1. **Two dark frames**: shutter closed, no X-rays.
2. **Two flat frames of the same scene**, repeated at one to three intensity
   levels. "Flat" only means smooth and **steady in time**; it doesn't have to be
   uniform, because the method removes fixed patterns. Good sources:
   - a fluorescent foil just above its absorption edge (e.g. a Cu foil above
     8.98 keV, an Fe foil above 7.11 keV), which lights the detector nearly
     isotropically;
   - wide-angle scattering from water or glassy carbon.

   Change the intensity with attenuators, not the exposure time, so the dark level
   stays the same. Stay well below saturation, and keep the beam stable between the
   two frames of a pair (watch the ion chamber).

**Run the tool:**

```bash
python tools/measure_gain.py --dark D1.tif D2.tif \
    --flat F_low_1.tif  F_low_2.tif \
    --flat F_mid_1.tif  F_mid_2.tif \
    --flat F_high_1.tif F_high_2.tif \
    --mask goodpix.bmp
```

It prints the read noise and the gain. Enter them in the 2D → 1D tab with
*I(q) error* = **Poisson + gain**. Set the tab's **Offset** to the dark level, i.e.
the mean of a dark frame. Options:
- `--region X0 X1 Y0 Y1` (1-based pixels) restricts the measurement to a region,
  e.g. one detector module, avoiding the beamstop.
- `--mask` excludes bad pixels and module gaps.

**How it works.** The difference of two frames of the same scene cancels everything
fixed: the dark pattern, pixel-to-pixel sensitivity, an uneven beam. Only the random
noise remains, with twice the variance:

| Quantity | Formula |
|---|---|
| read noise | std(D1 − D2) / √2 |
| signal of each flat pair | mean((F1 + F2)/2 − dark) |
| variance of each flat pair | var(F1 − F2) / 2 |
| gain | slope of variance against signal |

With several pairs, plotting variance against signal should give a straight line
whose slope is the gain. Tested on simulated detector images with a fixed dark
pattern, ±10 % sensitivity variation and a 30 % beam gradient, it recovered gain
7.98 (true 8) and read noise 12.01 (true 12).

**Scintillator-based flat panels and phosphor CCDs** spread each photon's light over
several pixels. Neighbouring pixels then share noise, and the per-pixel measurement
**underestimates the gain**, by 9× in a simulation with 3×3 light spread. Add
`--block 12` (or larger) to also measure on summed pixel blocks, and increase the
block size until the gain stops rising. Use that value; it can still be ~10 % low
when the spreading is strong. If no stable value appears, use the **SEM** error
model with narrow q bins instead.

**Already dark-subtracted images.** If your acquisition software subtracts a dark
frame pixel by pixel, set the Offset to 0. The subtracted dark adds its own read
noise, so enter `read noise × √(1 + 1/m)` for a dark averaged over m frames: √2 × read
noise for a single dark frame.

## For a future Claude session picking this up

Read `PROGRESS.md` in full before writing code. It contains the MATLAB algorithm/format
details extracted from the source so you don't have to re-read the 5900+2400+4600 lines
of MATLAB again, plus the phase plan and any open decisions left unresolved.

If the session runs on the user's Windows machine, PyQt6 is available. Run the GUI
tests and look at `widget.grab()` screenshots rather than writing Qt code blind.
