"""Measure a detector's gain and read noise (photon transfer method).

For the "Poisson + gain" error model of the 2D → 1D tab.  Needs, all taken
with the same exposure time and detector settings:

* two **dark** frames (no X-rays);
* one or more **pairs of flat** frames: two exposures of the same, steady,
  smooth illumination (see the README for what to use).  Several pairs at
  different intensities make the result more reliable.

    python tools/measure_gain.py --dark D1.tif D2.tif --flat F1a.tif F1b.tif \\
        [--flat F2a.tif F2b.tif ...] [--mask goodpix.bmp] [--region X0 X1 Y0 Y1]

How it works.  A pixel in detector units (ADU) has variance
``gain * signal + read_noise**2``.  Subtracting two frames of the same scene
removes everything fixed (dark pattern, pixel-to-pixel sensitivity, a
non-uniform beam) and leaves only the random noise, with twice the variance:

* read noise  = std(D1 − D2) / sqrt(2)
* for each flat pair: signal = mean((F1 + F2)/2 − dark),
  variance = var(F1 − F2) / 2
* gain = slope of variance against signal (fitted through the read-noise
  intercept for one pair; a straight-line fit for several).

Images are read with pySAXSproc's own loader, so any format the Viewer opens
works.  Region coordinates are 1-based pixels, as in the Viewer.
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


def _frame(path: str) -> np.ndarray:
    from pysaxsproc.io import load_image

    image = load_image(path)
    return np.asarray(image.frame(0), dtype=float)


def measure(darks, flat_pairs, mask=None, region=None, block=1):
    """Return (gain, read_noise, rows) from arrays; rows = (signal, variance) per pair."""
    d1, d2 = darks
    use = np.ones(d1.shape, dtype=bool) if mask is None else mask > 0
    if region is not None:
        x0, x1, y0, y1 = region
        window = np.zeros_like(use)
        window[y0 - 1:y1, x0 - 1:x1] = True
        use &= window

    def binned(a):
        # Optional k x k summing, to test for noise shared between neighbours.
        if block == 1:
            return a[use]
        rows, cols = (s // block * block for s in a.shape)
        a = np.where(use, a, np.nan)[:rows, :cols]
        a = a.reshape(rows // block, block, cols // block, block).sum(axis=(1, 3))
        return a[np.isfinite(a)]

    read_noise = np.std(binned(d1) - binned(d2), ddof=1) / np.sqrt(2) / block
    dark = (d1 + d2) / 2
    rows = []
    for f1, f2 in flat_pairs:
        signal = np.mean(binned((f1 + f2) / 2 - dark)) / block ** 2
        variance = np.var(binned(f1) - binned(f2), ddof=1) / 2 / block ** 2
        rows.append((signal, variance))
    signals, variances = np.array(rows).T
    if len(rows) == 1:
        gain = (variances[0] - read_noise ** 2) / signals[0]
    else:
        gain = np.polyfit(signals, variances, 1)[0]
    return float(gain), float(read_noise), rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dark", nargs=2, required=True, metavar=("D1", "D2"))
    parser.add_argument("--flat", nargs=2, action="append", required=True,
                        metavar=("FA", "FB"), help="a pair of flat frames; repeatable")
    parser.add_argument("--mask", help="good-pixel mask (non-zero = good)")
    parser.add_argument("--region", nargs=4, type=int, metavar=("X0", "X1", "Y0", "Y1"),
                        help="use only this region, 1-based pixels (inclusive)")
    parser.add_argument("--block", type=int, default=1,
                        help="also sum k x k pixel blocks, to check for shared noise")
    args = parser.parse_args(argv)

    darks = [_frame(p) for p in args.dark]
    pairs = [(_frame(a), _frame(b)) for a, b in args.flat]
    mask = None
    if args.mask:
        from pysaxsproc.io import read_mask

        mask = read_mask(args.mask)
    gain, read_noise, rows = measure(darks, pairs, mask, args.region)
    print("pair   signal (ADU)   variance (ADU^2)")
    for i, (signal, variance) in enumerate(rows, 1):
        print(f"{i:4d}   {signal:12.4g}   {variance:16.4g}")
    print(f"\nread noise = {read_noise:.4g} ADU rms")
    print(f"gain       = {gain:.4g} ADU per photon")
    if args.block > 1:
        g_b, _, _ = measure(darks, pairs, mask, args.region, args.block)
        print(f"gain from {args.block}x{args.block} blocks = {g_b:.4g} ADU per photon"
              "  (much larger than above = noise shared between pixels; use this one)")
    if gain <= 0:
        print("\nWARNING: gain <= 0 -- the flats are too weak, saturated, or not steady.")
    print("\nEnter these in the 2D -> 1D tab: I(q) error = 'Poisson + gain'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
