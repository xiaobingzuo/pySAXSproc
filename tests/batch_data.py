"""Synthetic batch series for the Phase 6 tests: buffer, samples, buffer, samples.

Sample = buffer + c * sphere form factor (radius R -> Rg = sqrt(3/5) R).
Each serial has N_SHOTS shots with Gaussian noise of the stated error.
"""

import os

import numpy as np

Q_SAXS = np.geomspace(0.004, 0.6, 300)
Q_WAXS = np.linspace(0.4, 2.5, 200)
N_SHOTS = 8
RADIUS = 30.0
RG = np.sqrt(3 / 5) * RADIUS


def buffer_curve(q, level=1.0):
    return level * (0.05 + 0.002 / np.sqrt(q) + 0.02 * q ** 2)


def sphere(q, radius=RADIUS):
    x = q * radius
    return (3 * (np.sin(x) - x * np.cos(x)) / x ** 3) ** 2


def write(path, q, intensity, error):
    with open(path, "w") as handle:
        handle.write("% synthetic\n% q I err\n")
        for row in zip(q, intensity, error):
            handle.write(" ".join(f"{v:.7e}" for v in row) + "\n")


#: serial1 -> (sample name, concentration, special)
SERIES = {
    1: ("buf1", 0.0, ""),
    2: ("lysA", 1.0, "outlier"),        # shot 3 has a bubble-like drop
    3: ("lysB", 2.0, "damage"),         # low q rises shot by shot
    4: ("bkg2", 0.0, ""),
    5: ("bsaC", 1.5, ""),
}
OUTLIER_SHOT = 3


def make_series(root, serials=SERIES, seed=1, waxs=True):
    rng = np.random.default_rng(seed)
    saxs = os.path.join(root, "SAXS", "Averaged")
    wdir = os.path.join(root, "WAXS", "Averaged")
    os.makedirs(saxs, exist_ok=True)
    os.makedirs(wdir, exist_ok=True)
    for serial1, (name, conc, special) in serials.items():
        for shot in range(1, N_SHOTS + 1):
            truth = buffer_curve(Q_SAXS) + conc * 0.2 * sphere(Q_SAXS)
            if special == "outlier" and shot == OUTLIER_SHOT:
                truth = truth * 0.8
            if special == "damage":
                truth = truth + conc * 0.2 * sphere(Q_SAXS, RADIUS * 3) * 0.04 * (shot - 1)
            error = 0.003 * truth + 1e-4
            stem = f"{name}_{serial1:05d}_{shot:05d}.dat"
            write(os.path.join(saxs, "S" + stem), Q_SAXS, truth + rng.normal(0, error), error)
            if waxs:
                wtruth = buffer_curve(Q_WAXS) + conc * 0.01 * np.exp(-((Q_WAXS - 1.4) / 0.3) ** 2)
                if special == "outlier" and shot == OUTLIER_SHOT:
                    wtruth = wtruth * 0.8
                werror = 0.003 * wtruth + 1e-4
                write(os.path.join(wdir, "W" + stem), Q_WAXS, wtruth + rng.normal(0, werror), werror)
    return root
