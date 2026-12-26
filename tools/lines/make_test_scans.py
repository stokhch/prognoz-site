#!/usr/bin/env python3
"""Test scans for find_lines.py: SSPC-like level1 files (planes R and L, a table without EXTNAME, channels in
reverse order) made from the real level2 scan of the site copy, with a known line added to one source.

    python3 tools/lines/make_test_scans.py OUTDIR F0_GHZ FWHM AMP X0_ARCSEC
    python3 tools/lines/make_test_scans.py /tmp/t1 7.0 0.10 0.15 -581     # line at 7 GHz, 10 % wide, in the source at -581"

Three files (azimuths 0, +2, +4) go to OUTDIR/2026/11/. AMP = 0 gives the same scans without a line.
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import find_lines as F  # noqa: E402

SRC = os.path.join(HERE, "..", "..", "data", "ratan", "2026", "11", "20261106_115716_sun0_out.fits")


def card(k, v):
    if isinstance(v, bool):
        return ("%-8s= %20s" % (k, "T" if v else "F")).ljust(80)
    if isinstance(v, str):
        return ("%-8s= '%-8s'" % (k, v)).ljust(80)
    return ("%-8s= %20s" % (k, repr(v))).ljust(80)


def block(cards):
    s = "".join(cards) + "END".ljust(80)
    return s.ljust((len(s) + 2879) // 2880 * 2880).encode("ascii")


def pad(b):
    return b + b"\0" * ((-len(b)) % 2880)


def write_level1(path, R, L, freq, tq, hdr):
    nch, nx = R.shape
    cube = np.stack([R, L], axis=1).astype(">f4").tobytes()
    h0 = block([card("SIMPLE", True), card("BITPIX", -32), card("NAXIS", 3), card("NAXIS1", nx), card("NAXIS2", 2),
                card("NAXIS3", nch)] + [card(k, v) for k, v in hdr.items()])
    tab = np.zeros(nch, dtype=[("f", ">f4"), ("t", ">f4")])
    tab["f"], tab["t"] = freq, tq
    h1 = block([card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2), card("NAXIS1", 8), card("NAXIS2", nch),
                card("PCOUNT", 0), card("GCOUNT", 1), card("TFIELDS", 2), card("TTYPE1", "FREQ"), card("TFORM1", "1E"),
                card("TTYPE2", "TQSUN"), card("TFORM2", "1E")])
    with open(path, "wb") as fh:
        fh.write(h0 + pad(cube) + h1 + pad(tab.tobytes()))


def make(out, f0, w, amp, x0, seed=1):
    sc = F.read_scan(SRC)
    f, x, h = sc["freq"], sc["x"], sc["header"]
    rng = np.random.RandomState(seed)
    d = os.path.join(out, "2026", "11")
    os.makedirs(d, exist_ok=True)
    disk = np.abs(x) < 0.6 * sc["R"]
    paths = []
    for k, az in enumerate((0, 2, 4)):
        I, V = sc["I"].copy(), sc["V"].copy()
        for c in range(len(f)):
            g = np.exp(-0.5 * ((np.log(f[c]) - np.log(f0)) / (w / 2.3548)) ** 2)
            prof = np.exp(-0.5 * ((x - x0) / (np.hypot(255.0 / f[c], 30.0) / 2.3548)) ** 2)
            peak = np.max(I[c][np.abs(x - x0) < 40]) - np.median(I[c][disk])
            I[c] += amp * g * peak * prof
            V[c] += 0.3 * amp * g * peak * prof           # the line is partly polarized
            I[c] += rng.normal(0, 0.002 * np.median(I[c][disk]), len(x))
        R, L = I + V, I - V
        hdr = dict((key, h[key]) for key in ("CRPIX1", "CDELT1", "SOLAR_R", "DATE-OBS", "TIME-OBS") if key in h)
        hdr["AZIMUTH"] = float(az)
        o = np.argsort(-f)
        p = os.path.join(d, "20261106_1%02d716_sun+%d.fits" % (15 + 4 * k, az))
        write_level1(p, R[o], L[o], f[o], sc["tqsun"][o], hdr)
        paths.append(p)
    return paths


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    a = sys.argv
    for p in make(a[1], float(a[2]), float(a[3]), float(a[4]), float(a[5])):
        print(p)
