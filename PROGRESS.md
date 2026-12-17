# pySAXSproc — Progress & Roadmap

_Last updated: 2026-12-02_

**Read this file first when resuming work.** It has everything extracted from the
MATLAB source so you don't need to re-read ~13,000 lines of MATLAB again. Update the
changelog at the bottom whenever you make a decision or finish a chunk of work.

## Status: Phases 1–6 implemented; awaiting real-data runs

What exists right now:

- **`oned/`** — Phase 4 (1-D averaging and SAXS/WAXS merging; SAXSLee + SWAXSmerge).
  Qt-free: `logfile.py` (Log `#Z` parsing, S/W/P names, measurements, default folders),
  `curves.py` (read, average, write .avg), `merge.py` (α/β fit, merged curve, merge log).
  Qt: `panel.py` (the 1D tab). Phase 5: `subtract.py` (Qt-free background subtraction,
  `_bsub.dat` writing) and `subtract_panel.py` (the Subtract tab).

- **`conversion/`** — Phase 3. Qt-free: `qbins.py` (the five q-spacing modes),
  `maps.py` (q map, `qCMap` correction map, q-index map, sector mask), `integrate.py`
  (`circularavgnew2c` port + batch scaling), `masks.py` (selection shapes, threshold,
  mask edits, BMP writing), `metadata.py` (`.meta` / HDF5-header It, I0, energy),
  `plan.py` (cached maps for one detector), `run.py` (convert images, write `.dat`),
  `setupfile.py` (save/load qCalibration-compatible setup `.mat`). Qt: `mask_panel.py`
  (Mask tab), `panel.py` (2D → 1D tab).
- **`model/settings.py`** — `ConversionSettings` (q bins, offset, limits, abs-int,
  sector, normalisation, output folder), held by the session as `session.conversion`.
- **`calibration/`** — Phase 2. Qt-free: `tilt.py` (tilted-detector model,
  ring prediction, q at a pixel), `peaks.py` (`fitSliceGauss` port), `fit.py`
  (bounded Nelder-Mead geometry fit). Qt: `panel.py` (the Calibration tab).
- **`io/matfile.py`** — reads MATLAB `.mat` files in **both v5 and v7.3** (HDF5)
  format, and applies a setup struct's geometry fields.

- **`model/`** — complete. `constants.py` (physics constants, the five detector presets
  with their exact `detParam` values, the five calibrant standards), `geometry.py`
  (`ScatteringGeometry`, `ImageOperation`, `MATLAB_FIELD_MAP`), `session.py`
  (`Session`, `LoadedImage`, subscriber-based change notification).
- **`io/`** — complete for reading. `beamline.py` (HDF5 layout sniffing behind an
  `H5Probe` Protocol so it is testable without h5py), `hdf5.py`, `images.py`
  (tifffile → imageio → Pillow fallback chain), `loader.py` (`load_image`,
  `list_image_files` with Name/Time/Size ordering, `list_subdirectories`,
  orientation handling).
- **`viewer/`** — Phase 1 GUI. `scaling.py` (Qt-free intensity scaling and percentile
  colour limits), `qtcompat.py`, `canvas.py` (matplotlib canvas, zoom/pan, pixel
  readout, beam-centre marker), `browser.py` (SAXSimageviewer-style path bar +
  subfolder list + file list + sort/filter), `panel.py` (the Viewer tab wiring all
  of it to the `Session`).
- **`batch/`** — Phase 6 (batch processing; bioSAXSmatV4 "Avg by serials"). Qt-free:
  `serials.py`, `outliers.py`, `atsas.py`, `figures.py`, `pipeline.py`, `report.py`.
  Qt: `panel.py` (the Batch tab).
- **`app.py`** — main window, seven tabs (Viewer, Calibration, Mask, 2D → 1D, 1D, Subtract, Batch),
  File/Navigate menus. Launch with `python run_pysaxsproc.py` or
  `python -m pysaxsproc`.
- **`tests/`** — 337 tests, all passing, run with
  `python -I -m unittest discover -s tests` from the project root. `test_gui.py`
  drives the real widgets offscreen and skips itself where PyQt6 is missing.
  **Check for the "Ran N tests … OK" line**: a native crash in a GUI test (PyQt6
  aborts on an exception inside a slot) ends the run with no summary and no failure.

Not implemented: HDF5→TIFF conversion (`h5conv2tiff*.m`).

### ⚠️ What has NOT been verified on real hardware/data

**Since 2026-12-02 development happens on the user's Windows machine**, whose conda
base env has PyQt6 6.7.1, h5py, tifffile and scipy. So the GUI is no longer written
blind: `tests/test_gui.py` runs the Viewer → Calibration workflow offscreen
(`QT_QPA_PLATFORM=offscreen`), and screenshots can be taken with `widget.grab()`
(fonts render as boxes offscreen; that is the platform plugin, not a bug). Still
unverified:

- **No real calibrant image has been through the Calibration tab.** Every refine test
  uses synthetic patterns plus the ring points saved in the MATLAB example. The first
  real Agbeh/CeO2 image is the highest-value next check for Phase 2.
- **No real sample image has been converted, and no MATLAB-produced `.dat` has been
  compared.** The maps match MATLAB's stored maps and the averaging matches a literal
  transcription of the C code, but an end-to-end comparison — same image, same setup,
  MATLAB `.dat` vs pySAXSproc `.dat` — is the definitive Phase 3 check.
- **No real v7.3 setup file has been read.** The v7.3 reader is tested on a file
  hand-built to MATLAB's v7.3 layout (none was available); the first lab setup file
  will confirm it. `load_setup` compares the stored q map with the recomputed one and
  reports a mismatch, so a mis-oriented read would show up immediately.
- **No real `.meta` log** has been parsed; the format comes from `parseMetafile2.m`.
- **No real measurement Log file or real 1-D `.dat` set** has been through the 1D tab;
  the tests use a synthetic 12-ID-style folder (`tests/oned_data.py`). The `#Z` file
  name (first word) is certain; the date is found by pattern (SAXSLee took fixed token
  positions) and may be empty on real logs.

Phase 1 notes from before the move (2026-10-17), still true unless stated:

- **Nothing in the GUI is verified beyond what the user has clicked.** `canvas.py`,
  `browser.py`, `panel.py` and `app.py` are syntax-checked and AST-parsed by the test
  suite, and the Qt-free layers beneath them are unit-tested, but Qt-API details can
  only be caught by running it. When changing a Qt module, assume it is untested until
  the user says otherwise, and say so rather than implying it works.
- **The HDF5 read path has never been executed.** `hdf5.py` is written against the h5py
  API from documentation and against the MATLAB reader's behaviour; it needs a real
  beamline file to validate — particularly the axis order (see the "no transpose"
  note in `hdf5.py`) and the metadata key lists.
- What *was* verified: the whole non-Qt pipeline (load → offset → mask → scale →
  colour limits) against a synthetic Agbeh-like ring pattern written to a real file
  and rendered headlessly through matplotlib. Rings, beamstop, module gap and hot-pixel
  suppression all behaved correctly, and the beam centre landed at the flipped row
  position, confirming the orientation convention below.

Highest-value next test on a Windows machine: open a known-good **HDF5** file, since
that path is still entirely unexercised. If Qt itself fails to load, run
`python tools/diagnose_qt.py` before changing any code — that failure has never once
been a pySAXSproc bug.

### Orientation convention — do not change one half of this

MATLAB stores `saxs.image = flipud(raw)` and draws with `ydir normal`. pySAXSproc does
the same: `load_image` returns `flipud(raw)` and the canvas draws with `origin="lower"`.
Array indices therefore match MATLAB's `saxs.image` indices, so a beam centre from an
existing `.mat` calibration file still points at the same pixel. Keeping raw orientation
and drawing with `origin="upper"` would look identical on screen but would silently
invert the meaning of every stored beam-centre y-coordinate. The long version is in
`io/loader.py`'s module docstring.

## Decisions made (with the user, 2026-10-17)

1. **Restart from scratch.** An older partial port exists at
   `CMS_SAXS/pySAXSprocess/qCalibration.py` (~1600 lines, PyQt6, with a `qCalibration.ui`
   Designer file) — a prior attempt at porting `qCalibration2.m` (note: `qCalibration2.m`
   is a *different, older* MATLAB file than `qCalibration.mlapp`/`qCalibration.txt`,
   which is the one we're targeting — don't conflate them). The user chose to **not**
   build on that old port. It has not been deleted and could still be mined for ideas
   (e.g. its `calculate_q_rings` ring-overlay geometry function), but pySAXSproc's new
   code should not import from or depend on it.
2. **Single integrated GUI app**, not three separate programs. One PyQt6 app with
   panels/tabs for Viewer, Calibration, Conversion, sharing one in-memory data model.
   This replaces the MATLAB apps' base-workspace-variable coupling
   (`SAXSimageviewerhandle`, `qCalData`, `getgihandle`/`setgihandle`).
3. **Build order: Viewer → Calibration → Conversion.** Viewer first because its image
   loading/display is a shared dependency; it's also independently testable/useful.
4. **`.mat` read-compatibility is required** (confirmed 2026-12-02). Existing lab
   calibration files (`saxs`/`waxs`/`laxs` variables) must load without redoing the
   calibration, so the `scipy.io.loadmat` field-mapping work via `MATLAB_FIELD_MAP` is
   in scope.
5. **PyQt6 confirmed as the GUI toolkit** (confirmed 2026-12-02), not PySide6.
6. **Out of scope** (confirmed 2026-12-02): EPICS live detector monitoring, DICVOL
   export, the space-group plugin, and GISAXSLee integration. Do not port them.

## Phase plan

### Phase 1 — Viewer (replaces `SAXSimageviewer.m`) — **done, pending real-data run**

(Since Phase 2: the pixel readout now includes q once a beam centre is set, and the
beam marker is redrawn after every image load.)

Implemented:
- ✅ Image loaders: TIFF (tifffile → imageio → Pillow fallback), HDF5 with beamline
  auto-detection, multiframe stacks with a frame slider.
- ✅ Display: matplotlib canvas, linear/log/sqrt scaling, 7 colormaps (jet first, to
  match MATLAB screenshots), manual and percentile-based auto colour limits, zoom/pan
  via the matplotlib toolbar plus scroll-wheel zoom about the cursor, reset zoom.
- ✅ Pixel readout (1-based coordinates, to match MATLAB and stored beam centres) with
  intensity; q is plumbed through `format_pixel_readout` but stays `None` until
  Phase 2 supplies geometry.
- ✅ File browser: SAXSimageviewer-style path bar + subfolder list + file list, sort by
  Name/Time/Size with a direction toggle, substring filter, Ctrl+←/→ to step
  through a series.
- ✅ Mouse: right-drag pan, left-drag rubber-band zoom, left-click pixel pick,
  scroll zoom — matching SAXSimageviewer. File name captioned above the image.
- ✅ Image zoom Auto/Manual: editable 1-based X/Y range fields that track pan and zoom;
  Auto opens every image full-frame, Manual reapplies the recorded range so a scan
  series can be compared over the same region.
- ✅ Offset subtraction and file-based good-pixel mask (`read_mask`), applied in
  `Session.current_frame()` exactly as MATLAB's `loadImage` does.

Deliberately deferred (not blockers for 2D→1D):
- Line cuts (horizontal/vertical/radial). Pixel-based cuts could be added now; q-aware
  cuts want Phase 2 geometry, so both were left until the geometry exists.
- ~~Interactive mask painting~~ — done in Phase 3 as the Mask tab.
- EPICS live detector monitoring, DICVOL export, space-group plugin, GISAXSLee
  integration — **out of scope** (user confirmed 2026-12-02, decision 6).

### Phase 2 — Calibration (replaces `detQCalib.mlapp`) — **done, pending real-data run**

Implemented:
- ✅ Detector presets and auto-ID from image size; choosing a detector also loads its
  band width, ± fit ranges and default calibrant, as `updateDetectorSetting` does.
- ✅ Calibrant standards dropdown and nine Q rows with tick boxes.
- ✅ Live ring overlay (ring + dashed search band) that follows every geometry edit;
  "Pick beam centre" sets the centre from a click.
- ✅ Refine: peak search across each ring's band (`fitSliceGauss` port), then a bounded
  fit of beam X/Y, SDD and yaw within the ± ranges (0 = fixed). The result panel shows
  before/after, per-ring Δq, and flags any parameter that stopped at its limit.
- ✅ Fitted geometry lands in the shared session: the Viewer marks the beam centre and
  its status bar now reports **q** under the cursor.
- ✅ Load `.mat` setup (beam centre, SDD, yaw, energy, detector, calibrant q values).

**The tilt model, as confirmed against MATLAB output** (`calibration/tilt.py`): pixel
`(dx, dy)` from the beam centre sits at `(dx, dy·cos yaw, SDDrel + dy·sin yaw)`. The
ring points in `qCalDataExample.mat` fit this with q scatter 0.0008 Å⁻¹; the opposite
sign of the `sin` term gives 0.004+.

**`tiltcircle2` and `plotTiltCircle3` are obfuscated `.p` files** — their source cannot
be read. The fit's cost is therefore a reconstruction: Σ(q_model − q_ring)². On the
MATLAB example's own ring points it lands within 0.1 px / 0.7 px / 0.1 % (x / y / SDD)
of the geometry MATLAB stored, from two different starts. The *penalty value* is not
comparable with MATLAB's printed "Fitting penalty"; the geometry is.

Deliberate departures from detQCalib (each documented at the code):
- One ring routine for all yaws. detQCalib drew plain circles for yaw ≤ 5° while
  fitting *with* yaw, so its overlay could disagree with its own fit.
- Rings sampled uniformly in azimuth (closed form `r = t·SDDrel / (√m − t·k)`), not by
  stepping x as `calculateQringsYaw` does, which left gaps on near-vertical stretches.
- **Shape guard in the slice fit**: amplitude > 0, width < half the band, centre inside
  the sampled range. MATLAB accepted Gaussians fitted to the *tail* of a ring lying just
  outside the band, and the fit then walked away from the truth. On a synthetic 15°
  WAXS pattern started 11–15 px off: without the guard → 28 px / 4 % error; with it →
  0.01 px / 0.001 % after two refines. Identical results when the start was good.
- Fit parameters scaled by their ± range, and zero-range parameters dropped, instead of
  `fminsearchcon`'s 5 %-of-value simplex and `lb == ub`.
- Slice bounds inclusive of the last row/column (MATLAB's `< imgSize` excluded them).

Not ported: detQCalib's "Erase all lines" / per-ring delete (the overlay always mirrors
the tick boxes), and its `figure(2001)` peak scatter plot (peaks are drawn on the image).

### Phase 3 — Mask + 2D→1D (replaces `maskmaker` and `qCalibration.mlapp`) — **done, pending real-data run**

User's scope (2026-12-02): (a) mask making, (b) setup files for conversion,
(c) "a couple of options" for conversion — implemented as full / sector averaging,
the five q-spacing modes, and current-image / batch runs.

Implemented:
- ✅ **Mask tab**: polygon, circle and rectangle selection; threshold (below / above);
  mask / unmask / invert selection; invert mask; new / load / combine-with-file
  (`combineMask.m`) / save BMP; undo (20 steps). The mask is the session mask, so the
  Viewer, Calibration and 2D→1D tabs all use it.
- ✅ **Maps**: q map (Phase 2 model), `qCMap` correction map, q-index map, all
  matching MATLAB's stored maps (`TestMapsAgainstMatlab`). Cached in a
  `ConversionPlan`; changing only the q bins does not recompute the q map.
- ✅ **Averaging**: vectorised `circularavgnew2c`, identical column-for-column to a
  literal transcription of the C loop (`TestAzimuthalAverage`).
- ✅ **q bins**: Pixel / Linear / CombLinear / Log / CombLogLinear, MATLAB `combQs`
  semantics, "full detector q range" auto option.
- ✅ **Sector average**, include or exclude, drawn on the image with unused pixels
  greyed.
- ✅ **Normalisation**: It from `../Log/L<name>.meta` (`parseMetafile2`, including its
  set/actual exposure rescale) or the HDF5 header; `I × absIntCoeff / It × 1e-6`;
  `q × E_image / E_setup`.
- ✅ **Runs**: current image (all frames of a stack) or a batch of files with a
  progress dialog; a failing file is reported, not fatal; Eiger `master` files skipped.
  `.dat` in qCalibration's batch format, to `Averaged/` beside each image or a chosen
  folder.
- ✅ **Setup files**: save a qCalibration-compatible `.mat` (`saxs`/`waxs`/`laxs` by
  detector) + `SetupFiles/<name>_param.txt` + `_mask.bmp`; load v5 or v7.3, restoring
  geometry, mask and every conversion setting.

**Facts established from MATLAB's output and code (keep):**
- `calQCorrMap2(scatt.BeamXY-1, …)` in qCalibration confirms the 1-based shift.
- `qCMap = |r|²/cos α` against `(0, −L·sin yaw, L·cos² yaw)` — the **cos²** is in
  MATLAB and is reproduced (5e-8); the true normal differs by 0.12 % at 15° yaw.
  Kept so existing `absIntCoeff` values stay valid.
- `circularavgnew2c`: I = mean(raw − offset) × mean(qCMap) × 1e-6 — correction
  averaged per bin, not per pixel. Column 6 is that mean correction, not a raw count.
  Validity is `mask > 0` and `low < raw < high` on raw counts, before the offset.
- The batch writer multiplies by **another** 1e-6 (`data(:,2)*absIntCoeff/phd*1e-6`),
  so file intensities are ×1e-12 overall. Reproduced exactly; `absIntCoeff` absorbs it.
- `qRMap` from 34 of 301,453 pixels differs from MATLAB's: all sit exactly on a bin
  midpoint, where MATLAB's truncated π tips them into the lower bin.
- Mask files are in display orientation (`generateGoodPixelMap2.m`,
  `genNewPixelMask.m` write `flipud(...)`; maskmaker saves what it drew on the flipped
  image). Reading them unflipped is right — this closes the earlier open question.

**Deliberate departures** (each documented at the code):
- **Sector mask**: MATLAB's polygon construction is wrong whenever the two sector
  lines hit different detector edges — simulated for a centred beam, 80–100° gives the
  wedge but 30–60° and 200–340° give the *complement*. pySAXSproc uses the wedge
  anticlockwise from "from" to "to". A MATLAB setup with the sector on is loaded with
  a warning to check the drawn sector.
- **Out-of-range pixels** are excluded; `calQRMap` put them in the first bin. Saved
  `qRMap` uses MATLAB's 0 so the C code never indexes −1.
- Empty q bins are not written to `.dat`; stacks give one file per frame; the header
  says when intensities were *not* normalised (MATLAB always claimed they were).
- Setup files are written as MATLAB v5 (MATLAB loads it; 2 GB/variable is ample).
  `qMode` for log spacing is written `'LogQ'`, the spelling MATLAB's loader expects.
- qCalibration's single-image path used a different averaging routine and column
  set (`circavgnew2`); only the batch "suggested version" is ported.

- ✅ **Absolute-intensity calibration** (`conversion/absint.py`, added after the
  user supplied `CMS_SAXS/GlassyCarbon/`): water (cubic fit over 0.01–0.8 Å⁻¹,
  `0.01632 / p(0)`) or glassy carbon (`mean(I_ref / I_measured)` over 0.02–0.25 Å⁻¹
  against `GlassyCarbon_Laverage.dat`, APS USAXS 2009, now bundled as
  `src/pysaxsproc/data/`). From the last converted profile or any `.dat`. Departures:
  a coefficient already in the data (header line, or the one used for the last
  profile) is multiplied in, so the result is the *total* coefficient; exact-zero
  points (MATLAB's empty-bin rows) are ignored; glassy-carbon points outside the
  measured q range are skipped instead of making the mean NaN. Sanity on the user's
  files: `Swat3_00192_avg_bsub.dat` → 0.854 (cubic fit scatter 1.3 %); the measured
  column of `Glassy Carbon Calibration.xlsx` → 1.346 with 1.1 % ratio scatter over 81
  reference points (that spreadsheet uses a different, fixed-factor workflow, so it is
  a shape check, not a reference value). `Experiment.pxp` (Igor) was not opened.

Not done: HDF5→TIFF conversion; MATLAB's `pixelBaseQ` is P-code, so Pixel mode's bin
count (one per pixel to the furthest corner) is an informed guess.

### Phase 4 — 1D averaging and SAXS/WAXS merging (SAXSLee, SWAXSmerge) — **done, pending real-data run**

User's scope (2026-12-03): SAXSLee's basic 1-D functions (read the Log file, extract
S/W file names, choose curves to display in linear/log, remove outliers, average) and
SWAXSmerge's SAXS/WAXS merge. Default input `SAXS/Averaged`, `WAXS/Averaged`; averaged
output `Processed`; folders changeable.

Read: `SAXSLee.m` (menus, toolbar, controls), `SAXSLee_openspec.m` (Log parsing:
`#B` beamline, `#Z <file>` per shot), `SAXSLee_selectscan.m` (filter = all words),
`SAXSLee_scanplot.m` (12IDB/12IDC: `S…`→`SAXS/<averageDir>/S….dat` + `WAXS/…/W….dat`,
`P…`→`PE/`), `SAXSLee_loaddata.m` (2-column files get err = √|I|), `SAXSLee_plot.m`,
`SAXSLee_scanmerge_old.m` (the Σ button: S and W averaged separately, name = common
prefix cut at last space/underscore, `.avg` to `<path>/Processed`, metadata means in
the header), `SAXSLee_scanmerge.m`, `SAXSLee_mrgker.m` (mean I, err √Σσ²/N, first
curve's q), `SAXSLee_loadmeta.m` (`SAXS\Averaged\S`→`Log\L`, `.dat`→`.meta`),
`SAXSLee_saveresult.m`, `SAXSLee_getfolders.m`, `SAXSLee_dataControlmenu.m`
(Remove = the outlier tool); `CMS_SAXS/SWAXSmerge.m` in full (computeMerge,
buildMergedData, save/append log, single/batch/two-curve modes, default q range).
Not ported (outside the stated scope): SAXSLee's background/solvent subtraction,
absolute-scale tools, normalisation, Guinier/model fitting, peak finder, monitor.

Implemented: 1D tab — Open Log / Open data folder; measurement tree (shots under
`S<sample>_<serial1>`, dates, filter); per-shot colours with S and W sharing one;
plot styles, error bars, legend, SAXS/WAXS toggles; **click a curve to identify it**,
*Untick picked* removes it (SAXSLee's Remove); Average ticked shots (per measurement,
S and W separately, `.avg` in Processed with metadata means); Merge ticked
measurements (average of ticked shots → `SW….dat` + `SWAXS_merging.txt`; one shot →
named after the shot, as SWAXSmerge), Merge two curves, extra files, q1/q2 lines.

Departures (documented in code): curves on different q grids are interpolated onto
the first (SAXSLee assumed identical grids); averaging uses `nanmean`/`nansum` over
the interpolated range; `.avg` header column label says `I(q)_err` (SAXSLee wrote
`sqrt(I(q))` though the column is the propagated error); colours per shot, not per
sample (SWAXSmerge) — so repeats are distinguishable for outlier removal.

Known property (not a bug, also in SWAXSmerge): when WAXS is featureless in the
overlap, α and β are nearly degenerate — on the synthetic data with 2 % noise the fit
gave α = 3.54 instead of 2.5 while the merged curve stayed continuous. README tells
users to fix β in that case.

### Phase 5 — Background subtraction of averaged 1-D data — **done, pending real-data run**

User's scope (2026-12-03): I_sub = I_sample − α·I_bg − β (α ≈ 1, β ≈ 0); up to 12
sample/background sets; plot sample, background and subtracted; adjust α; with one
set, option to plot α·background; save `*_bsub.dat`, default in the sample's folder,
output folder selectable; header gives parent files, α and β.

Implemented: `oned/subtract.py` (`subtract`, `scaled_background`,
`background_on_sample_q`, `bsub_name`, `bsub_path`, `write_bsub`) and the Subtract tab
(`oned/subtract_panel.py`): 12-row table (Use, Sample, Background, α, β — typed-only
fields), Load samples / Background for all / per-row setters / Clear, fine α slider
0.8–1.2 for the selected row, copy α/β to all rows, plot toggles (sample, background,
subtracted, α·background enabled only with one row in use, error bars, legend),
click/right-click on curves, output folder, Messages panel as in the 1D tab.

Choices (not specified by the user): background interpolated onto the sample's q,
result limited to the shared q range (no extrapolation); σ_sub = √(σ_s² + (α σ_b)²)
with α, β exact; α·background drawn as α·I_bg + β so it is exactly what is subtracted;
an existing `_bsub.dat` is overwritten.

### Phase 6 — Batch SAXS processing (bioSAXSmatV4) — **done, pending real-data run**

User's scope (2026-12-04): given SAXS/WAXS 1-D folders and a serial1 sequence
(`1-5,8, 25-30, 12-15` = `1:5;8,25:30,12:15`, processed in that order): reject
outliers, average, subtract the latest background (name containing "buf"/"bkg";
α = 1, β = 0), Guinier (autorg) and P(r) (datgnom) for SAXS only; WAXS averaged and
subtracted. Folders default `SAXS/Averaged`, `WAXS/Averaged`, `Processed`,
changeable. ATSAS location settable (tested with C:\ATSAS\ATSAS-4.1.2\bin). Figures
(averaging with outliers, I(low q) vs serial2, subtraction, Guinier, PDDF) and the
results in a Word report, default `myReport.doc`, name changeable.

Read: `bioSAXSmatV4.m` `AvgbySerials_Callback` (file search `*_%05d_*.dat`, ≥3 shots,
`findCurveOutliers` on q1–q2 with qSeg segments, mean of good shots, err √Σσ²/N, `.avg`
header with outlier scan #, figures 1001/1002, buffer/sample by "buf"/"bkg" with
`newFn(1)=='S'`, bsub = samp − buf, autoRgMat, Word via ActiveX, Auto_Avg.log /
Auto_result.log), `bioSAXSdefault` (Q1 0.01, Q2 0.5, algorithm [1 1 1], nMAD 4,
alpha 0.05, critP 0.2, damage on, qSeg 2, report `myReport.doc`, result dir
`Processed`), `findCurveOutliers.m`, `y2distances.m`, `chebyDistances.m`,
`mtCrossCorrelation.m`, `autoRgMat.m`, `callAutoRg.m`, `callAutoGnom.m`, `calDatRg.m`,
`autoGNOM_Callback`. **Unreadable (p-coded):** `outlierIndex.p`, `detectDamage.p`,
`findFilesbySerNum.p`, `findQrange.p`, `readGNOM.p`, `readData.p`.

Implemented: `batch/` package and the Batch tab (see README). ATSAS 4.1.2 checked:
`autorg -f ssv` prints `Rg σ I0 σ first last quality aggregation file`; `datgnom
-r Rg -o out` writes a GNOM 5 `.out` (Real space Rg/I(0) with ±, "Real space range:
0 to Dmax", "Total Estimate: x (text)", fit rows of 5 columns, P(r) rows of 3).

Departures (by choice, documented):
- Outlier rule is ours (the MATLAB one is p-coded): default robust scale + shape χ²
  against the leave-one-out median; MATLAB-like metrics as an option. Since
  2026-12-04 both run in two passes (severe 6σ, then minor 4σ on the remaining shots,
  robust σ both times, pass 2 not iterated) -- see the changelog for why. Measured on
  simulated 10-shot series (README numbers). A first version on plain χ² against the
  all-shot median gave ~0.7 false rejections per clean series with 0.2 % beam jitter
  -- both the χ² tail and the even-N median bias contributed.
- Damage: linear trend of I(low q ≤ 0.03) vs serial2 with σ-significance classes 2/3/5
  and a 1 % minimum drift (MATLAB classes 1/3/5 from an unreadable function).
- 1–2 shots: averaged without outlier test (MATLAB skipped them).
- WAXS outliers default to the SAXS outlier shots; WAXS is subtracted too (MATLAB batch
  subtracted SAXS only).
- datgnom given `--first` = autorg's first point and `--last` = last point with
  q <= 0.35 Å⁻¹ (setting `pddf_q_max`, user request 2026-12-04); `_bsub.dat` drops points with no
  error estimate (masked bins) so ATSAS point numbers match the file.
- Figures are PNG composites; report built with python-docx, `.doc` via Word COM when
  available (else `.docx`); no table of contents (Word would prompt to update fields),
  a summary table instead.

## Shared data model — field inventory (for the Python dataclass design)

Both MATLAB apps use the **same field names** inside differently-named variables —
`saxs` struct in the viewer, `qCalData.scatt` in the calibration apps, and
`saxs`/`waxs`/`laxs` as the top-level `.mat` variable name on disk (name depends on
detector: `saxs`=Pilatus2M/Eiger9M/Other, `waxs`=Pilatus300K/900K, `laxs`=PEXRpad).
**Preserving these field names (or documenting an explicit rename mapping) matters** so
existing lab `.mat` calibration files stay loadable.

Fields observed across the viewer (`saxs` struct) and calibration apps (`qCalData.scatt`):

- Geometry: `BeamXY`/`center` ([x,y] beam center in pixels — **watch for `[yc,xc]` order
  swap**, seen inconsistently in the viewer code), `SDD`, `SDDrel` (SDD in pixel units,
  = `SDD/pSize`), `yaw`/`tiltangle`, `pSize`/`psize`, `row`/`col` or `imgsize`, `eng`/
  `xeng`, `wavelength`/`waveln`.
- Detector identity: `detector` (name string), `isPilatus2m` (integer code: `1`=Pilatus2M,
  `0`=Pilatus300K, `2`=PEXRpad, `3`=Pilatus900K, `4`=Eiger9M, `-1`=Other), `beamline`,
  `h5entry` (HDF5 dataset path, beamline-dependent).
- Calibrant: `calibrantName`, `calibrantImageFile`, `calibrantImagePath`,
  `calibrantQValues`, `qStandard`/`qStandardIndex`.
- Masks: `mask`/`maskimage`, `sectorMask`, `sectorMaskOn`, `sectorMaskExclude`,
  `sectorA1`, `sectorA2`, `arbitraryMask`, `arbitraryMaskOn`.
- Q machinery: `qMap`, `qCMap` (correction map), `qRMap` (bin index map), `qArray`,
  `qMin`, `qMax`, `qNum`, `qMode` (`'Linear'|'LogQ'|'Pixel'|'CombLinear'|
  'CombLogLinear'`), `combQs` (5-element breakpoints/steps array for combined modes).
- Normalization/corrections: `offset`, `limits` (2-element count cutoff), `absIntCoeff`,
  `absIntStandard`/`absIntStandardIndex`, `qtime_normalize`, `qTrans4BSF`,
  `qSampleThickness`/`SampleThickness`, `qBackSubtract`/`BackScaleFactor`,
  `qScaleFactor`/`ScaleFactor`, `qScaleI0`/`ScaleI0Fieldname`, `polarization`,
  `airpath`, `detpath`, `empty_BS`, `empty_I0`, `background_T`, `background_exptime`,
  `background_I0`, `backgroundimage`.
- Image state (viewer-only): `image`, `imgname`/`imagename`/`dir`, `frame` (HDF5
  multiframe slice index), `imgoperation.{LeftRight,UpDown,Transpose}`,
  `isAutoSetupUpdate`, `specfile`.

On-disk persistence (`qCalibration.mlapp`'s `pbSaveSetup_Callback`):
- `.mat` file: `save(file, <saxs|waxs|laxs>)`, variable name chosen by detector type
  (see `isPilatus2m` mapping above).
- Companion `<name>_param.txt`: human-readable text dump of the struct, in a
  `SetupFiles` subfolder.
- Companion `<name>_mask.bmp`: the pixel mask rendered as an image, same subfolder.

## HDF5 beamline auto-detection logic (from `SAXSimageviewer.m` `loadImage`)

Order of probing (brittle — recommend reimplementing as an explicit, testable,
ordered list of "sniffers" rather than copying the try/except chain verbatim):
1. Try dataset `/dp` → `beamline='dp'`, `h5entry='/dp'`.
2. Try attribute `/entry/instrument/source/facility_beamline` → APS 12-ID convention,
   `h5entry='/entry/data/data'`.
3. Check `NX_class` attribute at `/entry`.
4. Check root attribute `'detectors'` → NSLS-II LiX beamline convention. For LiX,
   enumerate top-level HDF5 groups and prompt the user to pick a group + detector
   (SAXS/WAXS); dataset path becomes `/<group>/pil/data/pil1M_image` (SAXS) or
   `/<group>/pil/data/pilW2_image` (WAXS).
5. If all probes fail, prompt user to pick beamline manually from: `12-ID-B`,
   `12-ID-C`, `NSLSII-LiX`, `NSLSII-LiX-WAXS`.

Multiframe HDF5 (3-D stack) is supported; a `frame` index selects the displayed slice.

## MATLAB files read, unreadable, and still unread

These live in `../CMS_SAXS/` and should be actually opened when the work starts, not
guessed at.

Read for Phase 2 (2026-12-02): `calculateQrings.m`, `calculateQringsYaw.m`,
`fitSliceGauss.m`, `checkInMask.m`, `findPeakCenter.m`, `q2rad2.m`, `eng2wlen.m`,
`calQCorrMaps.c`. **Unreadable**: `tiltcircle2.p`, `plotTiltCircle3.p`,
`calQCorrMap2.p` (and every other `.p` file) — MATLAB P-code is obfuscated; treat
those as black boxes and validate against saved MATLAB output instead, as Phase 2 did.

Read for Phase 3 (2026-12-02): `circularavgnew2c.c`, `circavgnew2c.m`,
`circularavgnew3.c` (diff only), `calQRMap.c`, `calAllMaps.m`, `genSectorMask2.m`,
`combineMask.m`, `genNewPixelMask.m`, `generateGoodPixelMap2.m`, `parseMetafile2.m`,
`SAXSimagviewer/2Danalysis/maskmaker.m`, and the relevant parts of
`qCalibration.txt` (q arrays, sector mask, save/load setup, the three process paths,
abs-int). Unreadable: `pixelBaseQ.p`, `genQArray.p`.

Still unread:
- `readHdf5.m` — HDF5 image reader used by qCalibration (compare against the viewer's
  own HDF5 loading logic for consistency).
- `h5conv2tiff.m` / `h5conv2tiff2.m` — HDF5→TIFF batch conversion utility (Phase 3,
  low priority).

Note: several of these have **compiled MEX/C implementations** (`.c`, `.mexa64`,
`.mexw64`, etc.) alongside or instead of `.m` files — the C source is the actual
algorithm reference in those cases since the `.m` may just be a stub/wrapper, or may not
exist at all (check before assuming a `.m` equivalent exists).

## Open questions / decisions needed before or during implementation

- ~~`.mat` read-compatibility~~ — resolved 2026-12-02: yes, required (decision 4).
- ~~PyQt6 vs PySide6~~ — resolved 2026-12-02: PyQt6 (decision 5).
- ~~Phase 1 defer-list scope~~ — resolved 2026-12-02: out of scope (decision 6).
- ~~Mask orientation~~ — resolved 2026-12-02 from the MATLAB code: mask files are
  written in display orientation, so reading them unflipped is correct.
- ~~Writing `.mat` setup files~~ — done in Phase 3.
- ~~Absolute-intensity calibration from a standard~~ — done (user supplied the
  glassy-carbon data, 2026-12-02).
- ~~Conversion "options"~~ — user confirmed nothing further (2026-12-02).

## Changelog

- **2026-10-17**: Project kicked off. Explored MATLAB source tree (`CMS_SAXS/`,
  `SAXSimagviewer/`), discovered pre-existing partial port
  (`CMS_SAXS/pySAXSprocess/qCalibration.py`), decided not to build on it per user
  request. Dispatched sub-agent analysis of `SAXSimageviewer.m` and of
  `detQCalib.txt`/`qCalibration.txt`; findings recorded above. Created folder
  scaffold, `README.md`, this `PROGRESS.md`. **No implementation code written yet.**
  Next session should start Phase 1 (Viewer): read `SAXSimageviwerLoadimage.m` and
  `SAXSfilelist.m` in full, then implement `src/pysaxsproc/io/` image loaders (TIFF +
  HDF5 with beamline auto-detection) and a minimal `src/pysaxsproc/viewer/` display
  widget.
- **2026-10-17 (later)**: **Phase 1 implemented.** Wrote the full `model/` layer
  (constants, geometry, session), the full `io/` read layer (beamline sniffer, HDF5,
  TIFF/generic images, loader), and the `viewer/` GUI (scaling, canvas, browser,
  panel) plus `app.py` with its three tabs and `run_pysaxsproc.py` launcher.
  50 unit tests, all passing.

  Decisions locked in during this phase, with reasons, so they are not silently
  reversed later:
  - **Orientation**: store `flipud(raw)`, draw `origin="lower"` — see the dedicated
    section above. This is the single highest-risk convention in the project.
  - **`H5Probe` Protocol**: the beamline sniffer takes an abstract probe rather than an
    `h5py.File`, so the five-step detection order is unit-tested with a fake probe in
    an environment with no h5py. Keep this when extending the sniffer.
  - **No transpose on HDF5 reads**: MATLAB's `h5read` reverses dimensions and
    `openccdfile.m` undoes that with `R'`/`permute([2,1,3])`; h5py already returns
    on-disk order, so adding a transpose would double-correct. Noted in `hdf5.py`.
  - **RGB images are rejected, not greyscaled**: a colour image is never valid detector
    data, and quietly converting it would hide a wrong-file mistake.
  - **Percentile colour limits (1 / 99.5), excluding exact zeros**: the direct beam and
    hot pixels would otherwise compress the whole pattern; zeros are excluded because
    masked regions and module gaps are a large fraction of the detector. When the two
    percentiles coincide the range widens relatively rather than falling back to
    min/max (which would hand the range straight back to the outliers).
  - **Non-positive pixels are clipped, not NaN'd, before log**: zeros and post-offset
    negatives are normal; NaNs would punch holes in the colormap.
  - **Qt-free seam**: `model/`, `io/` and `viewer/scaling.py` never import Qt, so
    scripted headless reduction stays possible and the risky maths stays testable.
    `tests/test_viewer.py` AST-parses the Qt modules so syntax errors still fail the
    suite without PyQt6 installed.

  Because the GUI could not be run, it was put through a dedicated static
  review; five real defects were found and fixed, all with reproduced
  matplotlib evidence. Worth knowing about, since each is easy to reintroduce:
  - **Colourbar recreated per image shrank the axes ~7% every load**
    (0.724 → 0.449 of figure width over eight loads). `Figure.colorbar(ax=...)`
    steals a fraction of the *current* axes rectangle each call, and
    `Colorbar.remove()` after `Axes.clear()` fails to restore the position.
    Fixed by creating the colourbar once and calling `update_normal` after.
    Regression test: `TestColorbarReusePattern` in `tests/test_viewer.py`.
  - **`mark_beam_centre` would raise `NotImplementedError`** removing overlay
    artists whose axes had already been cleared. Fixed with `_clear_overlays`.
    Latent in Phase 1 (nothing emits `EVENT_GEOMETRY_CHANGED` yet) but would
    have bitten immediately in Phase 2.
  - **Each keystroke in the browser's filter box re-read the image from disk**:
    the selection was restored after `blockSignals(False)`, so
    `currentItemChanged` fired. Fixed by restoring inside the blocked region.
  - **Opening a file in a new folder loaded it twice**, because `open_path`
    ends by updating the browser selection, which signals back. Fixed with a
    same-path guard at the top of `open_path`.
  - **A new image was drawn once with the previous image's colour limits.**
    Fixed with a `keep_limits` parameter on `ImageCanvas.set_image`.

  Also hardened: mask shape is validated before it is accepted (the session
  silently ignores a mismatched mask, so the old code claimed success while
  doing nothing); mask and offset changes now go through `Session.notify` so
  Phase 2/3 panels will see them; the offset resets when a new file loads; the
  "suppress widget signals" flag became a re-entrant counter; and a left click
  no longer picks a pixel while the matplotlib toolbar is in zoom/pan mode.

  **First real launch attempt failed, and is still failing — environment, not
  code.** On Windows, `from PyQt6 import QtCore` raises `ImportError: DLL load
  failed while importing QtCore: The specified procedure could not be found.`
  It fails before any pySAXSproc code runs, so the GUI remains unexecuted.

  The first diagnosis was **wrong and should not be repeated**: I attributed it
  to two colliding Qt builds (conda-forge `matplotlib` depends on `pyqt`, which
  installs conda's Qt6 next to the Qt6 inside the PyQt6 pip wheel). The user's
  `conda list "^(pyqt|qt6|qt-main)"` then showed only `pyqt6 6.11.0`,
  `pyqt6-qt6 6.11.2` and `pyqt6-sip 13.13.0`, all `pypi_0` — there is no conda
  Qt in that environment. The `matplotlib-base` pin stays as hygiene (it does
  remove a real collision risk) but it was not the cause here; do not present it
  as the fix.

  Remaining live hypotheses, untested: patch-level ABI skew between
  `PyQt6 6.11.0` and `PyQt6-Qt6 6.11.2`, or a stale Microsoft Visual C++
  2015-2022 Redistributable ("the specified procedure could not be found" is
  Windows for a missing exported symbol, which is what an old `msvcp140.dll`
  produces against a new Qt). `environment.yml` and `requirements.txt` now pin
  the three PyQt6 wheels as a matched 6.7.1 set rather than floating.

  Tooling added rather than guessing again: **`tools/diagnose_qt.py`** reports
  interpreter and conda prefix, installed Qt-related distributions, the PyQt6
  wheel layout and Qt DLL file versions, any second Qt6 DLLs under the conda
  prefix, every `msvcp140`/`vcruntime140` on the system with versions, a direct
  `ctypes` load of each Qt DLL (this is what names the failing library), and a
  per-submodule import. Run it before theorising. `qtcompat.py` distinguishes
  `ModuleNotFoundError` (not installed) from a binary load failure and now
  points at that script instead of asserting a single cause.

- **2026-10-17 (later still)**: **The GUI launches.** The PyQt6 DLL failure was an
  environment problem only; `environment.yml` and `requirements.txt` now pin the
  three PyQt6 wheels as a matched 6.7.1 set, and `tools/diagnose_qt.py` stays in
  the tree for the next time Qt will not load. Phase 1 is therefore no longer
  "never executed" — but note that only what the user has actually clicked is
  verified, and the HDF5 read path still has not been exercised.

  **Browser rebuilt to match SAXSimageviewer's left column** (user request, with
  a screenshot of the MATLAB GUI). Path bar with `…`/`↑` buttons, a short
  subfolder list, a tall file list, then sort and filter controls.

  The behaviour worth preserving, because it is the whole point of the two-list
  design: a measurement folder holds one subfolder per detector (SAXS, WAXS,
  PE), so **single-clicking a subfolder lists its images without changing the
  current folder** — the siblings stay on screen and switching detectors is one
  click. Double-click descends; `↑` goes back up and re-selects the folder just
  left. This is why there are two distinct entry points: `set_root` (this folder
  is the current folder — used by Browse and the File menu) and `set_directory`
  (show this folder's images, with its siblings listed — used when arriving via
  a file path, e.g. Ctrl+O). Mixing them up makes the detector folders vanish
  from the list, which is the failure mode to watch for.

  Sorting by Name / Time / Size with a direction toggle was added at the same
  time; Time + descending is the live-acquisition case. The sort lives in
  `io/loader.py` (`list_image_files(..., sort_by=, reverse=)`), not in the
  widget, so it is unit-tested without Qt — as does the new
  `list_subdirectories`. Ties break on lowercased name: detector files often
  share an mtime to the second, and a list that reorders itself between
  refreshes is unusable when arrow-keying through a scan. 58 tests pass.

  **Display defaults changed to log / 0 / 5** (user request). The two live
  together in `viewer/scaling.py` as `DEFAULT_SCALING` and `DEFAULT_LIMITS`,
  because the limits are in the units of the *scaled* image — 0–5 means
  1 to 100 000 counts under log10, and would be meaningless under linear.
  `TestDisplayDefaults` asserts that coupling so changing one without the
  other fails the suite.

  This also changed the colour-limit *policy*, which is the part to think
  about before touching it. Limits are now sticky across file loads instead
  of autoscaling every image: stepping through a scan series is a comparison,
  and limits that move per file make two frames impossible to compare by eye.
  A new "Auto (per image)" checkbox (default off, which greys the Min/Max
  spins when on) opts back into the old behaviour, and the old button became
  "Auto scale now" for a one-shot fit. Mechanically, the panel passes
  `keep_limits=not auto` into `ImageCanvas.set_image` and
  `rescale=auto` into `set_scaling`, and `ImageCanvas._limits` is seeded with
  `DEFAULT_LIMITS` rather than `None`.

  **Image zoom Auto / Manual** (user request, mirrors SAXSimageviewer). Four
  editable X/Y range fields mirror the visible region and follow pan, scroll
  zoom and the toolbar's rubber band; they are **1-based**, like the status-bar
  readout, and `_range_values()` is the only place that subtracts the 1. With
  Auto (default) every newly loaded image opens full-frame; with Manual it
  opens on the recorded range, which is what makes a scan series comparable
  over one feature. The intended gesture is "zoom to the feature, then click
  Manual" — so switching to Manual deliberately does *not* change the view.

  Three traps found while building it, all still live if this code is
  refactored:
  - **`Axes.clear()` silently drops the `xlim_changed`/`ylim_changed`
    callbacks** while leaving the same `CallbackRegistry` object in place, so
    the subscription *looks* intact (verified on matplotlib 3.10.9). Without
    reconnecting, the range fields track zoom until the first
    differently-shaped image and then freeze forever. `ImageCanvas`
    reconnects via `_connect_view_callbacks()` after every clear;
    `TestAxesClearDropsLimitCallbacks` guards the matplotlib behaviour.
  - **Loading an image resets the axes**, which emits `view_changed` and would
    overwrite the manual range *before* `_apply_zoom_policy` reads it back —
    so the locked region would silently become "whole image" on the first
    load. Fixed by wrapping the redraw in `_suppressed()` and having
    `_on_view_changed` return early while suppressed.
  - **Manual selected before any image is loaded** would otherwise lock
    matplotlib's empty 0..1 axes and show a one-pixel corner. The
    `_zoom_range_set` flag makes `_apply_zoom_policy` fall back to full range
    until the fields hold something real.

  The spins use `setKeyboardTracking(False)` so typing "1024" does not redraw
  at 1, 10, 102; `ImageCanvas.set_view` additionally ignores inverted or
  degenerate ranges rather than clamping them, since those come from
  half-typed numbers.

  **MATLAB-style mouse bindings** (user request): right button held = pan,
  left drag = rubber-band zoom to the box, left *click* = pick a pixel,
  scroll = zoom about the cursor. The user chose this mapping explicitly over
  the alternatives (no click-to-zoom-in, no modifier keys), and chose to keep
  pixel picking on the plain left click — so zoom and pick share a button and
  are separated **on release** by `interaction.is_drag` (5 screen px). That
  moved `pixel_clicked` from the press handler to the release handler; the
  earlier press-based version would fire at the start of every zoom drag.

  The arithmetic lives in the new Qt-free `viewer/interaction.py`
  (`is_drag`, `shift_limits`, `zoom_limits`, `ordered_span`) so the one part
  of the GUI that is pure maths is unit-tested even though the event plumbing
  cannot be. Points worth keeping if this is refactored:
  - Pan captures the axis limits **once, at press**, and applies every motion
    event to those. Accumulating per-event deltas drifts, because each delta
    is measured against limits the previous event already moved.
  - The delta is computed through `transData.inverted()` at the current
    limits, which is valid because panning does not change the scale.
    Checked numerically against a real `Axes`: the grabbed point follows the
    cursor to within a rounding error and the range width is unchanged.
  - The zoom box is built from **screen** coordinates, not `event.xdata`,
    because a release outside the axes has `xdata is None` — and releasing
    just past the edge is the normal way to zoom to a corner.
  - Each axis is tested for drag separately, so a deliberately thin box
    (zoom in x across a whole detector row) is not rejected as degenerate.
  - Both handlers stand down while `NavigationToolbar2QT.mode` is set, so the
    toolbar's own zoom/pan still work rather than fighting ours.

  **File name above the image** (user request): `ImageCanvas.set_title`, with
  the frame number appended for a stack. It is an axes title rather than a
  QLabel so it appears in figures saved from the toolbar — the cost is that
  `Axes.clear()` drops it, so the text is stored on the canvas and re-applied
  after every clear, the same trap as the limit callbacks above. 69 tests pass.

  Next session: Phase 2 (calibration). Start by reading, in this order,
  `calculateQrings.m`, `calculateQringsYaw.m`, `tiltcircle2.m` and `fitSliceGauss.m`
  from `../CMS_SAXS/`. Also worth reading `circularavgnew2c.c` early even though it is
  Phase 3 — it is the heart of the conversion and still unread, so every Phase 3
  estimate in this document remains provisional.

- **2026-12-02**: User confirmed two open questions: `.mat` read-compatibility with
  existing lab calibration files is required, and PyQt6 stays as the toolkit (decisions
  4 and 5), and that EPICS monitoring, DICVOL export, the space-group plugin and
  GISAXSLee integration are out of scope (decision 6). Corrected the stale test count (61 → 69)
  in the status section.

- **2026-12-02 (later)**: **Phase 2 implemented.** First session on the user's own
  Windows machine, where PyQt6 runs — so the Calibration tab was exercised for real
  (offscreen tests + screenshots), not written blind.

  How the geometry was pinned down, since `tiltcircle2.p` cannot be read:
  `CMS_SAXS/qCalDataExample.mat` holds a real MATLAB session — refined ring points,
  the fitted geometry, the bounds, and a `qMap` from the C MEX file. That settled the
  yaw sign, the 1-based origin (the q-map matches only at 1-based coordinates), and
  showed a plain q-residual cost reproduces the stored calibration. A 9 KB extract is
  in `testdata/matlab_reference.npz` (`tools/make_matlab_reference.py` documents it),
  so these checks run without the MATLAB tree.

  Found while testing, worth remembering:
  - **The shape guard in `fit_slice`** (see the Phase 2 section) came from a failing
    synthetic test, not from theory: tail-of-ring fits pass MATLAB's acceptance test
    and drag the fit away. MATLAB users avoided it by lining rings up by hand first;
    with the guard, a second Refine recovers from a start 11–15 px off.
  - **`Session.set_image` re-applied the detector preset on every file load**, which
    would have reset a fitted beam centre to nominal the moment the user stepped to the
    next frame. Now only when the detector *changes*. `TestSessionKeepsCalibration`.
  - **Overlay plots rescaled the axes**: matplotlib's `plot` autoscales by default, so a
    beam centre off the detector (y = 928 on a 619-row Pilatus300K, as in the real
    example) zoomed the image out to 972 rows. All overlays now pass
    `scalex=False, scaley=False`; `test_overlays_do_not_move_the_view` guards it.
  - The canvas's single overlay list became named layers (`set_overlay(key, lines)`),
    so rings, peaks and beam marker redraw independently. Layers are lost when an
    image of a new shape clears the axes, so the panels redraw them after `set_image`.
  - `_as_float` in the `.mat` reader turned a missing field into NaN (then crashed on
    `int(NaN)`); it now returns None.

  Next session: Phase 3. Read `circularavgnew2c.c` (and `circavgnew2c.m`) and
  `calQRMap.c` first. Reuse `calibration.tilt.q_at` for the q-map — it is already
  validated against MATLAB's. Before Phase 3, ideally run one real calibrant image
  through the Calibration tab, and ask the user about the mask-orientation question.

- **2026-12-02 (evening)**: **Phase 3 implemented** — Mask tab, 2D → 1D tab, setup
  files. User asked for (a) mask making, (b) setup files, (c) conversion options.

  Method, as in Phase 2: port from readable source, then pin to MATLAB's own output.
  The example session now also supplies `qCMap`, `qRMap` and `qArray` samples
  (fixture regenerated, 16 KB). Where MATLAB's algorithm is C, the tests compare with
  a literal loop-for-loop transcription of the C rather than a second vectorised copy.

  Found along the way, worth remembering:
  - **Setup files are `-v7.3`** (HDF5) in qCalibration's `pbSaveSetup`, which
    `scipy.io.loadmat` cannot read — the Phase 2 reader would have failed on most real
    lab files. `io/matfile.load_mat` now reads both formats into plain dicts.
  - **MATLAB's sector mask is buggy** (see Phase 3 section): found by porting
    `genSectorLine`/`genPolygonVoxels` and running them, not by reading.
  - **The NaN-means-True bug came back** in `setupfile._float`: a missing
    `sectorMaskOn` became `bool(nan) == True` and switched the sector on for a file with
    no sector fields. Fixed; `test_real_matlab_session` guards it. Any new MATLAB-field
    reader must treat absent as default, not NaN.
  - **PyQt6 aborts the process on an exception inside a slot.** A radio button checked
    during construction ran its slot before later widgets existed; the test run just
    stopped, with no failure reported. Connect signals after setting initial state.
  - Mask overlay colours: red vanished into jet's red/yellow centre; magenta (masked)
    and white (selection) are absent from jet.
  - The Phase 3 placeholders on `ScatteringGeometry` (`q_map`, `q_mode`,
    `count_limits`, `abs_int_*` …) were removed in favour of `ConversionSettings`;
    `geometry.offset` stays as the *viewer's* display offset only.

  Performance on an Eiger 9M (3262 × 3108): maps 1.8 s after a geometry change,
  0.35 s after a q-bin change, 0.26 s per image averaged.

  Next: real data. In order of value — (1) the same image + setup through MATLAB and
  pySAXSproc, compare the `.dat` files; (2) load a real v7.3 lab setup file;
  (3) a real calibrant image through Calibration; (4) a real HDF5 file. Then ask the
  user about absolute-intensity calibration from water / glassy carbon.

- **2026-12-02 (late)**: User confirmed no further conversion options, and added
  `CMS_SAXS/GlassyCarbon/` (reference curve, a water `.dat`, a calibration
  spreadsheet, an Igor experiment). Added absolute-intensity calibration — see the
  Phase 3 section. 150 tests pass. The reference curve is copied into the package
  so the app does not depend on the MATLAB folder.

- **2026-12-02 (night)**: Calibration-tab changes requested by the user:
  (1) **Refine mask**: "Load mask…" in the Refine box loads a mask used only for
  refining; without one, the Mask tab's (session) mask is used. Skipped pixels are
  tinted magenta. A mask of the wrong size is refused. (2) **Manual display range**:
  Min / Max fields beside Auto scale, in the units of the chosen scale (log10 counts
  for log), kept in step after autoscale, scale changes and new images.
  (3) **Energy default 13.3 keV** — changed in `ScatteringGeometry`, so every tab
  starts there (MATLAB's default). (4) **Layout**: Geometry value fields sized from
  the font to fit `-99999.999`, ± fit-range fields fixed to fit `9999.9`; Standard
  moved out of the ring grid (its label was setting the Q-column width and squeezing
  the q fields), q fields sized to fit `99.99999`.
  Offscreen screenshots can now render real text: set
  `QT_QPA_FONTDIR=C:/Windows/Fonts` together with `QT_QPA_PLATFORM=offscreen`
  (without it every glyph is a box, so widths cannot be judged). 155 tests pass.

- **2026-12-03**: q-bin changes requested by the user. (1) CombLinear defaults
  dq1 0.00025, q2 0.1, dq2 0.0005, q3 0.35, dq3 0.001 (the request said "q2: 0.35"
  twice; read as q3). (2) CombLogLinear defaults q2 0.1, log points 100, dq2 0.002,
  q3 0.35, dq3 0.005. (3) New **3Log** mode, `qChoice = 6`: `[n1, q2, n2, q3, n3]`,
  log-spaced, exactly n1 + n2 + n3 points (q2 and q3 counted once); defaults
  100, 0.1, 100, 0.5, 50. Points now shows the resulting count for every derived mode
  and updates on each edit. "There should be redundant q values" was read as *no*
  repeated q values: `qbins.remove_duplicates` runs on every array.
  Design points: each segmented mode keeps its own five parameters
  (`ConversionSettings.combs`; `settings.comb` is the current mode's), because the
  user's defaults differ per mode and a shared array would turn CombLinear's dq1
  into CombLogLinear's q2 on a mode switch; Points is only *read* in Linear/Log, so a
  derived count never overwrites Linear's typed one. CombLinear now ends the array
  at q max when q2/q3 lie beyond it (MATLAB errored on q3 ≥ q max, which the fixed
  defaults would have triggered on every detector with q max < 0.35). 163 tests pass.

- **2026-12-03 (later)**: 2D→1D tab: **Load mask… / No mask** in the Mask and sector
  box (sets the shared session mask, so the Mask tab sees it; wrong size refused), and
  a **maps status line** in the Setup box. The user asked how maps are handled and
  when setup files can be saved — the answer was not visible in the GUI: maps are
  built automatically and cached in `ConversionPlan` (no "calculate maps" buttons as
  in qCalibration), and Save setup works whenever that line says the maps are ready.
  README now explains this. 166 tests pass.

- **2026-12-03 (evening)**: **Show maps…** button (2D→1D Setup box), the user's
  request, modelled on qCalibration's map figures (`pushbutton16`) and meant for
  diagnosing whether a setup is ready — "particularly the mask". `maps_view.py`
  (Qt-free panels) + `maps_window.py`. Current maps: qMap, qCMap, qRMap
  (out-of-range pixels blank, not bin 0), mask, *pixels used* (mask ∧ sector ∧ q
  range) and *mask on image* (magenta over the log image). Stored maps: reads any
  setup `.mat` without loading it, lists missing maps and size mismatches with the
  current image. Panels share axes and use display orientation (MATLAB's `imagesc`
  showed them upside down relative to the viewer). Checked on the MATLAB example:
  the stored mask's Pilatus300K module gaps and corner masks display correctly.
  171 tests pass.

- **2026-12-03 (night)**: Convert box changes requested by the user. Current image:
  *Write .dat* now **off** by default, new *Plot the 1D* **on** by default. Convert
  files: new *Plot each 1D*, **off** by default; files sorted **oldest first by
  modification time** before converting (`run.sort_by_time`; ties break on
  lower-cased name, unreadable files last). New **Progress** box replacing the modal
  progress dialog (which covered the plot): progress bar "#n / N", file name,
  It / I0 and their source, exposure, per-file time, elapsed and estimated remaining
  time, failure count, a per-file log, and a Stop button (checked between files;
  the convert buttons are disabled during a batch). 175 tests pass.

- **2026-12-03 (late night)**: 2D→1D tab number fields are typed-only (user request): `viewer/typed_spin.py` (`TypedDoubleSpinBox`, `TypedSpinBox`) — no arrow buttons, and the wheel and ↑/↓/PgUp/PgDn keys are passed on unhandled, so the wheel scrolls the panel instead of silently changing a value. Values commit on Enter or focus-out. Other tabs unchanged; reuse these classes there if the user wants the same. 176 tests pass.

- **2026-12-03 (later still)**: **Parallel Convert files** (user request). Worker
  *processes* (`concurrent.futures.ProcessPoolExecutor`, "spawn"), set up by
  `run.start_workers`; each worker builds its own `ConversionPlan` from geometry +
  settings at start-up (deterministic, and far cheaper than pickling ~200 MB of
  Eiger maps to each worker); only the mask is sent, as booleans. Results are
  bit-identical to sequential (tested), re-sorted into file-time order at the end.
  Measured, 24 Eiger 9M TIFFs, 24-core PC: sequential 0.36 s/file; 4 / 8 / 12
  workers 0.10 / 0.072 / 0.063 s/file after 3 / 4.5 / 6 s start-up — saturates past
  ~8 (per-file time inside a worker rises 0.41 → 0.75 s: memory/disk bound). Hence
  default 8 workers (capped at cpu_count − 1) and a fallback to sequential below 3
  files per worker. GUI: "Run in parallel" + typed-only worker count; the event loop
  polls futures every 0.1 s so the window and Stop stay responsive; Stop cancels
  unstarted futures. **Launcher fix needed for this:** `__main__.py` was unguarded
  (every spawned worker would have opened a GUI) and `run_pysaxsproc.py` imported Qt
  at module level (every worker would have loaded it); both now guarded.
  180 tests pass.

- **2026-12-03 (Mask tab revision)**, user requests: (1) tool selection as toggle
  buttons, **white = off, blue = on, none on at start** (the radio buttons showed every
  option blue on the user's Windows style); "Pan/zoom" is now simply no tool, and
  clicking the active tool again returns to it — exclusivity handled by hand because
  QButtonGroup cannot be un-pressed. (2) **Polygon/rectangle corners outside the image
  snap to the nearest edge point** (−0.5 / n − 0.5, so edge pixels are included):
  `ImageCanvas.clicks_outside_axes` (off by default) reports left clicks and moves
  outside the axes in data coordinates; the Mask tab enables it for those two tools.
  (3) **Load… stages the file as a selection** (its masked pixels), applied only by
  *Add to mask* — maskmaker's `loadmask`; "Combine with file" removed as redundant
  (load + add = combine). Apply buttons renamed **Add to mask / Remove from mask**
  (maskmaker's wording); the summary says when a selection is pending.
  (4) **Show mask / Show image** toggle. (5) **Min / Max** beside Auto scale.
  Also fixed: the word-wrapped summary label was clipped to one line in the scroll
  area (Qt height-for-width); it now reserves three lines. 185 tests pass.

- **2026-12-03 (Viewer)**, user requests: **beam-centre cross removed from the Viewer** (the q readout stays; the Calibration tab still draws its cross). **Image panel** now lists collection time, exposure, transmitted flux (It), X-ray energy, beam centre, SDD, user name, ESAF number — `viewer/info.py` (Qt-free `image_info`). Sources: HDF5 header (`Sample_Time` = qCalibration's "Data Collection Time", `ExposureTime`, `It_flux`/`It_phd`, `monoE`/`Wavelength`, `Beam_x/y_pixel`, `SDD`, `UserName`, `ESAFNumber`) or the `../Log/L<name>.meta` log; collection time falls back to the file time, energy to the setup's, each labelled. Beam centre/SDD show calibration *and* header values, one per line (header beam pixels shown as stored -- not verified against a real file whether they use flipped rows). Fixed: the info label (word-wrapped rich text) was clipped to its first line; wrap turned off. 188 tests pass.

- **2026-12-03 (Calibration layout)**, user requests: Calibrant-ring q fields are typed-only (`TypedDoubleSpinBox`, via `_spin(..., typed=True)`); Geometry fields keep their arrows. Geometry columns: value 25 % narrower than its previous stretched width and fit range wider by the same amount -- measured 172/71 px in the default window, now fixed at 129/114 px, expressed as 25.8 / 22.8 digit widths (`VALUE_COLUMN_DIGITS`, `RANGE_COLUMN_DIGITS`) so they scale with font and DPI; spare width goes to the label column. 190 tests pass.

- **2026-12-03 (error analysis, no code change)** -- the user asked whether the I(q) error
  makes sense. Monte Carlo (300 Poisson realisations per case; pySAXSproc's averaging is
  identical to `circularavgnew2c.c`) comparing reported errors with the true scatter of
  I(q) across realisations:
  - Column 3 (written to .dat; std of pixels in the bin / sqrt(n)) is right (ratio
    0.95-1.05) for isotropic data in narrow bins, at any count level, tilted or not.
  - It **overestimates when the true intensity varies inside a bin**: strong data
    (1e2-1e6 cts/px), q^-3, 25 log bins -> **19x, 7.8x, 4.1x, 1.8x** too large at
    q = 0.0035-0.018; same data in 200 linear bins -> <= 1.14x. Anisotropic samples
    likewise (cos 2phi +/-60 %: 4.7x at 240 cts/px). The scatter then measures the
    slope / anisotropy, not noise.
  - It **underestimates or is zero at very low counts** (~0.05 cts/px): 0.55-0.9x, and
    bins with all-zero pixels get error 0 (69 % of realisations in an 8-pixel bin) --
    which breaks weighted fits. Population variance (divide by n) also gives 0 for a
    1-pixel bin.
  - Column 4 (Poisson, sqrt(sum counts)/n) is within 0.94-1.05 in every case except the
    very-low-count one -- but is only valid for photon-counting detectors with offset 0
    (it uses raw - offset; wrong scale for the integrating PEXRpad).
  - Not included in either (by design, but worth stating in the header): uncertainty
    of It, of absIntCoeff, and the approximation I = mean(c) x mean(corr).
  - MATLAB's *single-image* path (`circavgnew2` -> `circularavgnew2b.c`, not ported)
    writes sqrt(sum c)/N / sqrt(N): error too small by sqrt(N); its intensities also
    lack the solid-angle correction. Old .dat files from "Process single image" are
    affected; batch files are not.
  Proposed to the user (not implemented): an error-model choice (pixel scatter =
  MATLAB / Poisson / larger of the two), a floor for zero-count bins, n-1 variance.

- **2026-12-03 (error model)**: user chose an **I(q) error** choice in the 2D→1D tab: **SEM** (default; `circularavgnew2c` column 3, MATLAB's batch output) or **Poisson** (`integrate.intensity_error`). Poisson uses sqrt(Σ raw)/N -- raw, not raw − offset as the C code's column 4 does: on a photon-counting detector every count is a photon and a subtracted constant does not remove noise; a noiseless pedestal only exists on integrating detectors, where Poisson does not apply (first test draft modelled a pedestal and 'failed' by sqrt(90/50) -- the test, not the code, was wrong). Column 4 itself is unchanged in `Profile` (C comparison test). New `Profile.raw_sum`. Recorded in the .dat header ('# I(q) error model: ...') and setup file (`errorModel`, ignored by MATLAB; absent -> SEM). Not done (offered earlier, not chosen): zero-count floor, n−1 variance, gain-corrected Poisson. 196 tests pass.

- **2026-12-03 (gain-corrected Poisson)**: third error model **Poisson + gain** for
  integrating detectors: sqrt(gain·Σ(raw − offset) + N·read_noise²)/N, offset = dark
  level; gain 1 / read noise 0 reproduces `circularavgnew2c` column 4 exactly (test).
  Gain and read-noise fields in the Intensity box (enabled only for this model), saved
  in setup files (`detectorGain`, `readNoise`) and the .dat header. Monte Carlo on a
  simulated integrating detector (gain 8, read noise 12, dark 100, slope across wide
  bins): this model matches the true scatter; plain Poisson is ~1/sqrt(8) too small.
  New **`tools/measure_gain.py`** (photon transfer: two darks + flat pairs, frame
  differences cancel fixed patterns): recovers gain 7.98 / read noise 12.01 (true 8 /
  12) through a fixed dark pattern, ±10 % sensitivity and a 30 % beam gradient.
  `--block k` handles noise shared between pixels (scintillator/phosphor spreading):
  with 3×3 light spread the per-pixel gain is 0.88 (9× low); 12–20 px blocks give
  7.05–7.07 -- still ~12 % low, documented. README section "Measuring detector gain
  and read noise" (what to image, flats from fluorescent foil / water / glassy carbon,
  vary attenuation not exposure, dark-subtracted data -> read noise × sqrt(1 + 1/m)).
  200 tests pass.

- **2026-12-03 (home folder)**, user request: File › Open folder (and the browser's '…', same action) sets `Session.home_directory`; `Session.start_directory()` (home → image folder → ~) is now the start of every file dialog in all four tabs -- several previously fell back to the process's working directory (Calibration's Load .mat setup passed ""). Browser emits `folder_opened` only for a deliberately opened folder, not navigation. Persisted with QSettings in **ini format** (`%APPDATA%/pySAXSproc/pySAXSproc.ini`, key `home_directory`), restored at launch (browser opens on it; a vanished folder is ignored). `PYSAXSPROC_SETTINGS` overrides the file -- the GUI tests set it so they never touch the user's settings. 204 tests pass.

- **2026-12-03 (display defaults)**, user report: Calibration / Mask / 2D→1D did not open on Max 5. Their canvases were seeded with DEFAULT_LIMITS (log 0–5) but every new image was drawn with `keep_limits=False`, i.e. auto-scaled. Now `keep_limits=True` always, as in the Viewer's Manual mode: open on log 0–5, user limits survive further images, Auto scale is one-off. 2D→1D gained a Display box (Scale, typed-only Min/Max, Auto scale), which it lacked. 204 tests pass.

- **2026-12-03 (Phase 4)**: 1D tab — SAXSLee averaging and SWAXSmerge merging (see the
  Phase 4 section). Read ~15 SAXSLee files and SWAXSmerge.m in full first. Validation:
  merge recovers α/β (2.4994 / 0.00999 vs 2.5 / 0.01, merged curve within 5e-6 of truth)
  and averaging matches SAXSLee_mrgker's formula exactly; GUI tests on a synthetic
  12-ID folder with a deliberate ×1.8 outlier (`tests/oned_data.py`): untick via plot
  pick → average equals truth to 1e-6, metadata mean uses only kept shots, merge writes
  SW file + log, PE skipped, no-Log folder mode, two-curve merge. 222 tests pass.

- **2026-12-03 (1D plot fixes)**, user report + request. **Plot shrank with a long legend**: reproduced in the real tab (40 shots → 80 entries): with the legend counted by the "constrained" layout, matplotlib warns 'axes sizes collapsed to zero' and the axes jump between redraws (a bare-Figure repro did *not* show it -- the tab's window size matters). Fix: `legend.set_in_layout(False)` + draggable legend; one entry per shot (WAXS twin omitted, same colour), 1–3 columns, capped at 40 ('... and N more'). **Right-click removal**: `CurvePlot` replaced pick events with its own nearest-curve search (`nearest_line`: distance to line segments in screen pixels, 8 px; ties go to the curve drawn on top -- found by a test where an average lay exactly on identical shots and the shot underneath was removed). Right-click: shot curve (S or W) → untick the shot; average / merged / extra → off the plot (files kept). Left-click still identifies. Ignored in toolbar zoom/pan mode and on the legend. 228 tests pass.

- **2026-12-03 (1D: open any folder)**, user request: *Open data folder…* lists every 1-D file (.dat/.avg/.txt/.csv/.chi/.xy) of any folder -- e.g. Processed, to merge averaged S/W pairs. `logfile.files_in_folder`, `DataFolders.single_folder` (SAXS = WAXS = PE = the folder; names keep their extension, `DataFolders.extension = ""`; output root = parent, or grandparent for SAXS|WAXS|PE/Averaged). `strip_data_extension` removes only data extensions (sample names may contain dots -- a first draft used splitext and would have cut 'Ssample1.5_…'). A W file is listed on its own only if its S twin is absent; WAXS plot labels are now built from the shot name ('W'+stem[1:]) so picking finds the row in both modes. A folder with no data files but a SAXS/Averaged subfolder keeps the old measurement-root behaviour. 231 tests pass.

- **2026-12-03 (1D merge usability)**, user requests: (1) **zoom kept while setting q1/q2** -- q spins and *Show q1/q2* now only move/show the two axvlines (`CurvePlot.set_q_lines`, no redraw); in addition every redraw keeps a user zoom: `draw` compares the current limits with the last autoscaled view (`_auto_view`, computed with `relim(visible_only=True)` so hidden q lines never stretch the axes) and restores them; full view returns on a style change or via Home (the toolbar nav stack is reset with the full view as Home, then the zoom pushed on top). (2) **Fix β ticked by default** (β = 0) -- the degeneracy noted in Phase 4; tests whose synthetic data has β = 0.01 now untick it. (3) **Merge dialog**: Select all / Clear, dark-grey selection (`SELECTION_STYLE`, #505050 / white), and >2 selected → every S/W twin pair merged (`pair_saxs_waxs`), unpaired reported -- 'select all' would otherwise contradict 'exactly two'. 235 tests pass.

- **2026-12-03 (1D: merge shots individually)**, user request: *Merge ticked shots individually* -- each ticked shot's own S/W pair fitted and written as SW<shot>.dat (+ merge log), no averaging (SWAXSmerge's batch was per shot). Kept in `merged_shots[stem]`, drawn as kind "merged_shot" in the shot's colour (the averaged merge stays black -- many black curves would be indistinguishable); right-click removes it. Result box adds mean/spread of α across shots. The fit-build-write step is now one helper `_write_merge` shared with *Merge ticked measurements*. 237 tests pass.

- **2026-12-03 (1D Messages panel)**, user request: the result label became a **Messages** group box with a read-only, scrollable, copyable `QTextEdit` (min 6 lines), keeping a timestamped history per run and a Clear button. Result lines now carry a level -- `("ok"|"warn"|"error", text)` -- rendered by `_report` (orange #c86400 for skipped, red #c8281e for failed; text HTML-escaped). Previously the 1D tab coloured nothing. `merge_two_curves(report=False)` when called per pair so pair merges log once; its failures (no overlap, bad fit) are now reported too, not only in the status bar. 239 tests pass.
- **2026-12-03 (Phase 5: background subtraction)**, user request: new **Subtract** tab and Qt-free `oned/subtract.py`. I_sub = I_sample − α·I_bg − β for up to 12 pairs, each with its own α and β (typed fields, defaults 1 and 0); fine α slider (0.8–1.2) on the selected row with live redraw; plot sample / background (dashed) / subtracted (thick), and with exactly one pair α·background (dotted, includes β); save `<sample>_bsub.dat` beside the sample or in a chosen folder, header with full parent paths, α, β, error formula, date. Background interpolated onto the sample q over the overlap only. CurvePlot got kinds `sample`, `background`, `subtracted`, `scaled_bg`. New `tests/test_subtract.py` (7) and `TestSubtractTab` in `test_gui.py` (4). 250 tests pass.
- **2026-12-04 (Phase 6: batch processing)**, user request: new **Batch** tab and Qt-free `batch/` package replacing bioSAXSmatV4's "Avg by serials": serial1 sequences (`-`/`:` ranges, `,`/`;` separators, order kept), outlier rejection (robust scale + shape χ² vs leave-one-out median, or bioSAXSmat metrics), averaging, background = last "buf"/"bkg" serial, subtraction α = 1 (SAXS and WAXS), ATSAS autorg + datgnom for SAXS samples (bin folder setting, auto-detected, remembered), radiation-damage trend, PNG figures, Auto_Avg.log / Auto_result.log, `<report>_summary.csv`, Word report (`myReport.doc` via Word COM, else `.docx`). Runs in a QThread with progress and Stop; closing the window waits for it. QSettings created before the tabs so the Batch tab can use it. New deps: python-docx, pywin32 (Windows). Tests: `tests/test_batch.py` (23, incl. a real ATSAS run when found, skipped otherwise), `TestBatchTab` (5), synthetic series in `tests/batch_data.py`, fixture `testdata/gnom_example.out`. 278 tests pass.
- **2026-12-04 (P(r) q range)**, user request: P(r)/GNOM fit range is q_min = autorg's first Guinier point (`--first`, as before) to q_max = 0.35 Å⁻¹ by default (`--last` = last point with q <= q_max; `BatchSettings.pddf_q_max`, *P(r) q max* field in the Batch tab). Fewer than 10 points in the range -> P(r) skipped with an error. A stale `.out` is deleted before datgnom runs. Report shows the q range fitted. 279 tests pass.
- **2026-12-04 (two-pass outliers, live figures)**, user report: (1) figures did not update during the batch -- the view only showed the selected row and only row 0 was ever selected; (2) the χ² method missed minor outliers next to severe ones. Fixes: the averaging/damage figure is embedded in the tab and follows the latest serial (*Follow the latest serial while running*); subtraction + Guinier/GNOM/P(r) are in a detached `FigureWindow` that opens at the first sample, follows too, and stays closed if the user closes it (button *Figure window* reopens). Outliers: two passes, `OutlierParams.n_severe` (6) then `n_mad` (4) on the shots left, reference and spread recomputed; χ² tested on log scale; `OutlierResult.severe` / `.minor`, `DetectorResult.severe` / `.minor`; red/orange in the figure; separate lists in messages, `.avg` header, Auto_Avg.log, report; GUI fields *Threshold, severe* and *Threshold, minor*. Developed on real data (W:/S12IDB/2026_Data/2026_2/Zuo_July8_Bio, serials 24:26,28:32, 45 shots each, copied locally -- nothing written to W:). Findings there: error bars ~2-3x the shot-to-shot scatter (χ² ≈ 0.13-0.4); shot 45 is half-exposed in every serial; shots ~39-44 of samples drift (sample running out); buffers show small periodic scale dips (~every 4.4 shots). Tried and rejected: (a) binned shape deviation without error bars -- less sensitive than χ², missed shots 39-41; (b) std-based pass 2 -- masked by groups of moderate outliers; (c) iterating the robust pass 2 -- erodes good shots (stripped the periodic dips in buffers). Result per serial (severe | minor): 24: 45 | -; 25: 43 44 45 | 26 40; 26: 2 42-45 | 39 40; 28: 45 | 44; 29: 42 | 11 43 44 45; 30: 43 45 | 20 33 42; 31: 43 45 | 20 29 33 42 44; 32: 45 | -. The samples also show a real 6-8 % fall of I(low q) over 45 shots (buffers flat), reported as radiation-induced break-down. Guinier figure x ticks fixed. Tests: two-pass and figure-window tests added. 281 tests pass.
- **2026-12-04 (report appended, not overwritten)**, user request: an existing report is extended with each new run (page break + title with date/time). `.docx`: python-docx opens it and `build_document(run, document)` appends. `.doc`: the new part is built as a temp `.docx` and Word inserts it (`Range.InsertFile` at the end, after `InsertBreak(wdPageBreak)`), then saves -- format stays Word 97-2003. Never touches a file it cannot patch: `.docx` locked/unreadable -> `<name>_<YYYYmmdd_HHMMSS>.docx`; `.doc` open in Word (opens read-only in our Word instance -> refused) or no Word -> `<name>.docx` beside it (appended to on later fallbacks). `BatchRun.report_note` explains; shown in Messages (orange when it fell back). Checked by hand with the `.doc` held open in a second Word instance: original unchanged, run went to `held.docx`. Tests: `TestReportAppend` (docx append, read-only file -> time-stamped file, `.doc` append via Word, skipped without Word). 284 tests pass.
- **2026-12-04 (tab names)**, user request: Viewer → **Image Viewer**, 1D → **1D Process**, Subtract → **Background Subtraction**, Batch → **1D Batch Process** (Calibration, Mask, 2D → 1D unchanged). Only the visible labels changed (`app.py` `addTab`); the attribute names (`window.viewer`, `.oned`, `.subtract`, `.batch`) and module names stay, so tests and code are unaffected. README headings/references and module docstrings updated. Earlier changelog entries keep the old names.
- **2026-12-04 (two sibling programs split off)**, user request: pySAXSproc is paused. Two independent programs were created beside it, each with its own README, PROGRESS, tests, requirements and environment, and no imports from pySAXSproc: **`../pyBioSAXSmat`** (package `pybiosaxsmat`; tabs 1D Process, Background Subtraction, 1D Batch Process; future SEC-SAXS, TR-SAXS) and **`../pySAXSImageProc`** (package `pysaxsimageproc`; Image Viewer tab + File > Load setup file for the q readout; future GISAXS/GIWAXS, 2-D SAXS, rheo-SAXS). Module paths inside them mirror pySAXSproc's so fixes can be carried across by comparing files. pySAXSproc itself is unchanged and still has all seven tabs.
- **2026-12-06 (GUI font size)**, user request: default GUI font 10 pt (was the system default, 9 pt here). `app.FONT_POINT_SIZE = 10`, applied to the whole application by `apply_font_size()` in `main()`; font family unchanged; matplotlib plot fonts unaffected. Test `TestFontSize`. 285 tests pass.
- **2026-12-07 (Stop plotting, batch figures option, parallel batch, Set Home Folder)**, user requests:
  (1) *1D Process*: plotting many curves blocked the window. `OneDPanel.redraw()` is now interruptible: once it takes longer than `PLOT_EVENTS_INTERVAL_S` (0.15 s), `processEvents()` runs between curves (`_plot_checkpoint`), so **Stop plotting** (new, bottom of the left panel, enabled only while plotting) and the tick boxes respond. Stop keeps the curves drawn so far (`plot_stopped`, orange message); a selection change during a plot sets `_replot` and the loop starts again with the new selection (nested `redraw()` calls never run a second plot). `CurvePlot.draw(checkpoint=...)` returns the number of curves drawn. Fast plots behave as before (synchronous, no event processing). Measured on 357 real files with error bars: full plot 6.5 s; Stop at 1.5 s returned at 1.6 s with 71 curves.
  (2) *1D Batch Process*: **Save figures** option (Report panel; `BatchSettings.save_figures`) -- off: no figures drawn, no PNGs, report text-only. **Run in parallel** + workers (`BatchSettings.workers`, default `DEFAULT_WORKERS` = min(8, CPUs-1)): `plan_jobs()` classifies the sequence by name first (each `Job` has its role and its earlier background jobs, latest first); `_run_parallel()` averages the backgrounds in a spawn `ProcessPoolExecutor`, then gives each sample the last earlier background that averaged (the sequential rule, so a failed background is skipped) and runs the samples in parallel; results are released in sequence order (logs, `on_result`, summary, report). Fewer than `PARALLEL_MIN_SERIALS_PER_WORKER` (2) serials per worker -> sequential. `BrokenProcessPool` -> remaining serials processed one at a time (`BatchRun.parallel_note`). Sequential runs use the same `run_job()`; `process_serial()` removed. Verified on the real serials 24:26,28:32: identical files/outliers/backgrounds/Rg in parallel and sequential; 16.9 s -> 7.5 s (4 workers), figures off 8.1 s -> 3.9 s.
  (3) *File* menu: **Open folder…** renamed **Set Home Folder…** (same action: the folder opens in the Image Viewer's list and becomes the home folder; dialog titled "Set home folder").
  Tests: stop / replot (TestOneDTab), `TestParallelAndFigures` (job planning, parallel = sequential incl. a failed background, small runs sequential, broken pool fallback, figures off), batch GUI options, File menu label. 294 tests pass.
- **2026-12-07 (browsing the frames of an HDF5 stack)**, user request, with `../w8_0068_00001.h5` (Eiger: `entry/data/data` (202, 1679, 1475) int32, LZ4 filter 32004, readable by this h5py) and a SAXSimageviewer screenshot (`<` `>` toolbar arrows, "Frame index = 34/202" in the status bar). Added: a **frame bar** above the Image Viewer canvas (`ViewerPanel._build_frame_bar`: first / previous / typed frame number (`TypedSpinBox`) / "/ N" / next / last / play-pause, Qt standard icons; buttons disabled at the ends and for single images); `step_frame`, `go_to_frame`, `toggle_play` (`PLAY_INTERVAL_MS` = 250, stops at the last frame and when another image is loaded); signal `frame_text` -> permanent status-bar label `MainWindow.frame_status` ("Frame index = 34/202"); Navigate menu: Next / Previous frame on PgDown / PgUp. The side-panel slider stays. **Lazy stacks**: `io.hdf5.read_image` returns `LazyStack` for 3-D datasets with more than one frame -- frames read on demand (file opened per read, so Windows does not lock it), per-frame transforms (display flip, image operation) added by the loader via `with_transform`, LRU cache of 4 frames, `np.asarray()` gives the whole stack, picklable without the cache. `LoadedImage` and all users go through `frame()` / `n_frames` / `frame_shape`, so nothing else changed. Measured on the example: open 2.8 s and 4 GB (float64) -> 2 ms; frame read 18 ms; a step ~0.2 s, mostly matplotlib drawing the image. Tests: `TestLazyStack` (test_io), `TestStackBrowsing` (test_gui). 302 tests pass.
- **2026-12-07 (easy zoom / pan / full image on all image pages)**, user report: on the Calibration page (and others) it could be hard to zoom out or get back to the full image with matplotlib's toolbar. Causes: matplotlib's Home returns to the first view *it* recorded (stale -- an earlier image, or one before our wheel / box zooms), and our zooms were not in its history; and while the toolbar's zoom/pan mode is on, the canvas ignores clicks. Changes, all in `ImageCanvas` so Image Viewer, Calibration, Mask and 2D -> 1D get them: buttons **Full / ＋ / － / Back** beside the toolbar (+ ⓘ help tooltip `VIEW_HELP`); toolbar subclass `_Toolbar` whose Home calls `show_full()`; **middle-drag pans**, **middle-click = full image** (right-drag still pans); keys on the canvas (focus on click): + / - zoom (`ZOOM_STEP` 1.5), F / Home / 0 full, arrows pan (`PAN_STEP` 10 %), Backspace back, Esc leaves the toolbar mode; zoom-out (wheel, button, key) **stops at the full image** (`interaction.zoom_view`); own view history (50) for Back, cleared on a new image; our view changes are pushed to the toolbar's history too; the view buttons also switch off an active toolbar mode (pan mode is named "pan/zoom" -- checked first; a test caught the wrong order). Left click/drag/double-click unchanged (picking, mask tools). Tests: `TestZoomAndPanMaths` (test_viewer), `TestCanvasZoomPan` (test_gui, real matplotlib mouse/scroll/key events). 313 tests pass.
- **2026-12-08 (Update list; 20 pairs; α scale)**, user requests: (1) *1D Process*: **Update list** (reload icon) re-reads the source -- Log file, opened folder or measurement folder (`_source_kind`) -- and rebuilds the tree, keeping ticks, expanded measurements, filter, edited folders, averages/merges and cached curves (only cache misses are dropped, so newly written files are found); a measurement whose shots were all ticked gets its new shots ticked; new measurements unticked; Messages reports "N new measurement(s), M new shot(s)" or "No new ...". Optional **Auto-update (30 s)** (`AUTO_UPDATE_INTERVAL_S`, QTimer, quiet on read errors). Buttons enabled once something is loaded. (2) *Background Subtraction*: `MAX_PAIRS` 12 -> 20. The α labels (0.8 / 1.0 / 1.2 in a row of QLabels) did not line up with the slider: replaced by `SliderScale`, which paints 0.8 ... 1.2 every 0.1 at the handle-centre position from the style (`QStyle.sliderPositionFromValue` over groove minus handle width), plus tick marks every 0.1 on the slider. Two crashes found and fixed while writing it: `QSlider.initStyleOption` is protected -- calling it from outside crashes PyQt6 on Windows (the option is now filled by hand, `SliderScale.style_option`), and `mapTo()` to a sibling widget crashes too (mapped through global coordinates instead). Measured: labels within 0.5 px of the handle centre. Tests: Update list (Log + folder, auto-update), alpha scale alignment, 20 rows. 317 tests pass.
- **2026-12-13 (auto-update every 10 s)**, user request: *1D Process* Auto-update interval 30 s -> 10 s (`AUTO_UPDATE_INTERVAL_S`; checkbox label and tooltip follow it). An update with nothing new only re-reads the Log text, so 10 s is cheap. 317 tests pass.
- **2026-12-14 (blue button text)**, user request: every push button and tool button has blue text (`BUTTON_TEXT_COLOUR` #0047b3), disabled ones grey (`BUTTON_DISABLED_COLOUR`), via an application style sheet set in `main()` by `apply_button_style()` (idempotent; only `color` is set, so the platform look stays). The Mask tab's toggle buttons (own `TOGGLE_STYLE`, which wins over the application sheet) got blue text too; their checked state stays white on blue (checked by rendering: white text pixels). Check boxes, radio buttons and tabs are unchanged. Tests `TestBlueButtons`. 319 tests pass.
- **2026-12-14 (one redraw per tick change)**, user request, pointing to the same fix made in another session (pyBioSAXSmat's copy of this tab: 1000-shot measurement 109 s -> 2.8 s). Cause, reproduced here: ticking a measurement makes Qt (auto-tristate) tick each shot, one `itemChanged` each, and every one ran a full `redraw()` -- 1, 2, ... N curves, O(N^2); unticking the same. Fix: `_on_item_changed` restarts a 0 ms single-shot `_redraw_timer`, so the redraw runs once when Qt has finished; `redraw()` stops a pending timer (it covers it); `stop_plotting()` also stops the timer and clears `_replot` (Stop used to end only the current redraw; the loop no longer restarts after a stop). Right-click remove and Untick picked now set `_updating` and redraw explicitly. Measured (local disk, 1000 shots, 300 points each): tick 0.90 s, untick 0.08 s, tick again 0.38 s, untick one shot 0.41 s; 200 shots before the fix: 5.5 s / 5.0 s / 5.1 s. Tests: `test_ticking_a_measurement_redraws_once` (exactly one redraw), `test_stop_plotting_cancels_a_waiting_redraw`; one test now calls `processEvents()` after a direct tree tick, as the real event loop does. 321 tests pass.
- **2026-12-16 (Image Viewer: newest first, Update list, auto-update)**, user request: the file list now opens sorted by **Time, descending** (`DEFAULT_SORT`, `DEFAULT_DESCENDING` in `viewer/browser.py`). Like the 1D Process page, **Update list** (reload icon) and **Auto-update (10 s)** (`AUTO_UPDATE_INTERVAL_S`, QTimer, off by default) below the filter box: `FileBrowser.update_list()` re-reads subfolders and files, keeps the selections, returns the number of new files and reports it via `list_updated` -> the main window's status bar ("2 new files." / "No new files."; the timer is quiet when nothing is new). `refresh_files` / `_refresh_folders` now leave the list alone when its contents are unchanged, so a 10 s auto-update does not reset the scroll position. Tests `TestViewerFileList`. 326 tests pass.
- **2026-12-16 (bold button labels)**, user request: push and tool buttons have bold labels -- `font-weight: bold` added to `BUTTON_STYLE` (app.py) and to the Mask tab's `TOGGLE_STYLE` (which overrides the application sheet). Layout checked with offscreen screenshots of the Viewer and 1D tabs: no button clipped. `TestBlueButtons` also checks `font().bold()`. 326 tests pass.
- **2026-12-16 ((x, y) readout top right)**, user request: on the Image Viewer the Full / ＋ / － / Back buttons jumped left and right while moving the mouse, because matplotlib's toolbar shows the "(x, y) = ... [value]" readout inside itself and its width changes. `_Toolbar` is now built with `coordinates=False` and its `set_message` writes into `ImageCanvas.coordinates_label`, right-aligned at the right end of the bar (size policy Ignored: a long readout is clipped, never widens the page), on one line (matplotlib's newline before the value replaced). Shared canvas, so Calibration, Mask and 2D -> 1D get it too. Test `test_xy_readout_is_top_right_and_buttons_stay_put` (Back button position unchanged by a long readout; label flush right). 327 tests pass.
- **2026-12-16 (Image Viewer: Setup Geometry panel, q_y / q_z axes)**, user request, after SAXSimageviewer's Plugin > Experiment Setup (`gisaxsleenew.m` `pbt_loadsetup_Callback`) and `CoordinateAxes2ImageAxes` (axistype 'q': `qy = (x - cx)*pxQ`, `qz = (y - cy)*pxQ`, `pxQ = Q/px` from `SDDcal`; ImageAxes ticks top/right, CoordinateAxes bottom/left; MATLAB source in `Documents/MATLAB/matSAXS/SAXSimagviewer/Imageviewer/`). Added: group **Setup Geometry** below Corrections (`ViewerPanel._build_setup_group`): Load setup file… (`load_setup_file`: `read_setup_mat` + `apply_setup_to_geometry`; alpha_i reset to 0 first so a transmission file does not inherit it), spin boxes BeamX/BeamY/SDD/Yaw/Alpha_i/Energy/Pixel size (`SETUP_FIELDS`; read-only with no arrows until **Edit values**; `keyboardTracking` off, so a change applies on Enter / focus-out; they edit `session.geometry` and notify `EVENT_GEOMETRY_CHANGED`, so Calibration / 2D -> 1D follow, and vice versa via `_sync_setup_fields`), **Show qy, qz axes** (on by default). New `ScatteringGeometry.incident_angle_deg` (MATLAB `ai`, in `MATLAB_FIELD_MAP`, written to saved setups); matfile aliases `center` -> BeamXY, `ai`. New Qt-free `viewer/qaxes.py`: `QAxes` with exact (not MATLAB's linear pxQ) maps along the beam row / column, `qy = k dx/R`, `qz = k(sin(psi - ai) + sin ai)` with psi the elevation on the yaw-tilted detector, analytic inverses for matplotlib's `secondary_xaxis/yaxis(functions=...)`; `is_preset_geometry` -- no q axes while the geometry is only the detector preset that image-size detection fills in (it is a guess; user asked for q after loading a setup). `ImageCanvas.set_q_axes` moves the pixel ticks to top/right and re-adds the secondary axes after `axes.clear()` on a new image size. Side panel now in a vertical-only scroll area (`_VerticalScrollArea`, minimum width from its contents -- a plain one cut off the right of every row). Checked by rendering: q = 0 on the beam centre, pixels top/right; hand check of the top edge (qz 0.287 1/Å at dy = 518 px, SDD 2000 mm, 0.172 mm, 13.3 keV, yaw 15°). Tests `TestQAxes` (test_viewer: agreement with `two_theta_at`, inverses, specular at 2k sin ai), `TestViewerSetupGeometry` (test_gui). 337 tests pass.

