"""Extract a small MATLAB reference fixture for the calibration tests.

Reads ``../CMS_SAXS/qCalDataExample.mat`` -- a real detQCalib/qCalibration
session saved by the MATLAB toolkit (Pilatus300K WAXS, yaw 15°) -- and writes
``testdata/matlab_reference.npz`` with:

* the stored geometry (``BeamXY``, ``SDDrel``, ``yaw``, ``wavelength`` ...),
* the refined ring points (``calibrant.data``), flattened to x, y, q arrays,
* a subsample of the ``qMap`` and ``qCMap`` computed by MATLAB's
  ``calQCorrMaps`` MEX file and of the ``qRMap`` from ``calQRMap``, with the
  1-based row/column of each sample, plus ``qArray``, ``qMode`` and
  ``limits``.

The full .mat is ~7 MB of maps; the fixture keeps the tests self-contained
without copying it into the project.  Re-run only if the source file changes:

    python tools/make_matlab_reference.py
"""

from __future__ import annotations

import os

import numpy as np
from scipy.io import loadmat

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "..", "CMS_SAXS", "qCalDataExample.mat")
TARGET = os.path.join(HERE, "..", "testdata", "matlab_reference.npz")

#: Sample every STRIDE-th row and column of the q-map.
STRIDE = 23


def main() -> None:
    data = loadmat(SOURCE, squeeze_me=True, struct_as_record=False)["qCalData"]
    scatt = data.scatt
    rings = np.atleast_1d(data.calibrant.data)
    xs = np.concatenate([ring.xy[0] for ring in rings])
    ys = np.concatenate([ring.xy[1] for ring in rings])
    qs = np.concatenate([np.full(ring.xy.shape[1], ring.q) for ring in rings])

    rows = np.arange(0, scatt.row, STRIDE)
    columns = np.arange(0, scatt.col, STRIDE)
    grid_rows, grid_columns = np.meshgrid(rows, columns, indexing="ij")
    q_map = np.asarray(scatt.qMap)[grid_rows, grid_columns]
    qc_map = np.asarray(scatt.qCMap)[grid_rows, grid_columns]
    qr_map = np.asarray(scatt.qRMap)[grid_rows, grid_columns]

    np.savez_compressed(
        TARGET,
        beam_xy=np.asarray(scatt.BeamXY, dtype=float),
        sdd_mm=float(scatt.SDD),
        sdd_px=float(scatt.SDDrel),
        yaw_deg=float(scatt.yaw),
        pixel_size_mm=float(scatt.pSize),
        energy_kev=float(scatt.eng),
        wavelength_a=float(scatt.wavelength),
        bounds_lb=np.array([data.userData.beamxLb, data.userData.beamyLb,
                            data.userData.SDDLb, data.userData.yawLb], dtype=float),
        bounds_ub=np.array([data.userData.beamxUb, data.userData.beamyUb,
                            data.userData.SDDUb, data.userData.yawUb], dtype=float),
        ring_x=xs, ring_y=ys, ring_q=qs,
        qmap_row_1based=(grid_rows + 1).ravel(),
        qmap_col_1based=(grid_columns + 1).ravel(),
        qmap_value=q_map.ravel(),
        qcmap_value=qc_map.ravel(),
        qrmap_value=qr_map.ravel(),
        q_array=np.asarray(scatt.qArray, dtype=float),
        q_mode=str(scatt.qMode),
        limits=np.asarray(scatt.limits, dtype=float),
    )
    print(f"wrote {os.path.normpath(TARGET)}: {len(qs)} ring points, {q_map.size} q-map samples")


if __name__ == "__main__":
    main()
