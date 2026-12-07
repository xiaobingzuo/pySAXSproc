# Test data

`synthetic_rings.tif` — a generated silver-behenate-like pattern, not real
measured data. It exists so the viewer can be smoke-tested without needing a
beamline file, which keeps "the app is broken" separate from "this file is
unusual."

What it contains, and what each part is there to check:

- **619 × 487 pixels** — the Pilatus300K size, so the detector
  auto-identification path runs and the Image box should report
  `detector: Pilatus300K`.
- **Eight evenly spaced rings**, centred at x = 244, y = 101 in *file*
  coordinates (1-based, y measured from the top of the file).
- **A beamstop disc** at the centre and a **vertical inter-module gap** at
  x ≈ 201–206, both zero-valued — these check that masked/empty regions do
  not drag the colour scale down.
- **One hot pixel** at 1e7 counts — this checks that the percentile colour
  limits suppress it. If the whole image looks uniformly dark blue with one
  bright dot, auto-scaling is not working.

## The orientation check

This is the single most important thing to verify, because getting it wrong
looks fine on screen but silently inverts every stored beam-centre
y-coordinate (see `io/loader.py`'s module docstring).

The beamstop is at y = 101 in the file. pySAXSproc stores `flipud(raw)` and
draws with `origin="lower"`, exactly as the MATLAB viewer does, so on screen
the beamstop should sit near **y = 519** (= 619 − 100), i.e. in the *upper*
part of the displayed image. Hover over the centre of the beamstop and read
the status bar.

If it reads y ≈ 101 instead, the flip was lost somewhere and existing `.mat`
calibration files will no longer line up.

## `matlab_reference.npz`

A 16 KB extract of `../CMS_SAXS/qCalDataExample.mat`, a real session saved by
the MATLAB toolkit (Pilatus300K, 15° yaw, beam centre off the detector). It
holds the stored geometry and fit bounds, the 1164 refined ring points with
their q values, and subsamples of the `qMap` and `qCMap` computed by
MATLAB's `calQCorrMaps` MEX file and the `qRMap` from `calQRMap`, plus the
`qArray`. `tests/test_calibration.py` uses it to pin the tilt
model, the yaw sign and the 1-based coordinate origin to what MATLAB actually
computed. Regenerate with `python tools/make_matlab_reference.py`.
