"""A synthetic 12-ID-style measurement folder for the 1D tests.

    <root>/test.log                      #Z lines, one per shot
    <root>/SAXS/Averaged/S*.dat          q I err, 0.005-0.9 1/A
    <root>/WAXS/Averaged/W*.dat          q I err, 0.6-3.0 1/A  (= (I + beta)/alpha)
    <root>/PE/Averaged/P*.dat
    <root>/Log/L*.meta                   photodiode etc.

Measurement "test239" (serial1 00028) has 3 shots; shot 3 is an outlier
(1.8x intensity).  "buffer" (00029) has 2 shots.  One PE shot.
"""

import os

import numpy as np

ALPHA, BETA = 2.5, 0.01
Q_SAXS = np.linspace(0.005, 0.9, 300)
Q_WAXS = np.linspace(0.6, 3.0, 200)


def truth(q, scale=1.0):
    return scale * (1.0 / (1.0 + (q / 0.05) ** 3) + 0.02)


def _write(path, q, intensity, error, header=()):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        for line in header:
            handle.write(f"# {line}\n")
        for row in zip(q, intensity, error):
            handle.write("\t".join(f"{v:.8e}" for v in row) + "\n")


SHOTS = {
    "Stest239_00028_00001": 1.0,
    "Stest239_00028_00002": 1.0,
    "Stest239_00028_00003": 1.8,     # outlier
    "Sbuffer_00029_00001": 0.3,
    "Sbuffer_00029_00002": 0.3,
}


def make_folder(root: str, noise: float = 0.0, seed: int = 0) -> str:
    rng = np.random.default_rng(seed)
    log = [
        "#F test.log",
        "#B 12IDB",
    ]
    for index, (stem, scale) in enumerate(SHOTS.items()):
        i_s = truth(Q_SAXS, scale) * (1 + noise * rng.standard_normal(Q_SAXS.size))
        i_w = (truth(Q_WAXS, scale) + BETA * scale) / ALPHA
        _write(os.path.join(root, "SAXS", "Averaged", stem + ".dat"),
               Q_SAXS, i_s, 0.01 * truth(Q_SAXS, scale),
               header=["Image Filename:  " + stem + ".tif"])
        _write(os.path.join(root, "WAXS", "Averaged", "W" + stem[1:] + ".dat"),
               Q_WAXS, i_w, 0.004 * np.ones_like(Q_WAXS))
        os.makedirs(os.path.join(root, "Log"), exist_ok=True)
        with open(os.path.join(root, "Log", "L" + stem[1:] + ".meta"), "w") as handle:
            handle.write(f"% Photodiode : {100 + index}\n% I0 : 5000\n"
                         "% X-ray Energy (keV) : 13.3\n% Exposure time (s) : 1.0\n")
        log.append(f"#Z {stem}.tif 1.0 Tue Mar 01 10:0{index}:00 2022 extra")
    pe = "Ppe_00030_00001"
    _write(os.path.join(root, "PE", "Averaged", pe + ".dat"), Q_WAXS, truth(Q_WAXS), 0.01 * Q_WAXS)
    log.append(f"#Z {pe}.tif 1.0 Tue Mar 01 10:09:00 2022 extra")
    log.append("#Z Stest239_00028_00001.tif repeated line is ignored")
    with open(os.path.join(root, "test.log"), "w") as handle:
        handle.write("\n".join(log) + "\n")
    return os.path.join(root, "test.log")
