#!/usr/bin/env python3
"""find_lines.py - search RATAN-600 solar scans for narrow-band spectral features (cyclotron lines,
absorption features, polarization inversions) in the spectra of local sources.

Data: SSPC level1 scans (*sun*.fits, planes R and L) and prognoz level2 scans (*_out.fits, planes I and V),
optionally gzip-compressed. Only numpy is required; matplotlib (optional) draws spectra of the best candidates.

Usage (run from the directory where the results should go; data are only read):
  python3 find_lines.py check  [--root DIR] [--day YYYY-MM-DD]     one scan: header, channels, sources, candidates
  python3 find_lines.py run    --from YYYY-MM-DD --to YYYY-MM-DD [--root DIR] [options]
  python3 find_lines.py locate [--where DIR ...] [--days 1996-05-10,1996-05-11,1996-05-12]
                                                                   look for files of given days on the disks
Options of run: --thr 5 (significance), --min-amp 0.03 (fraction of the I continuum), --plots 20, --inject 0.05,0.10 (amplitude, FWHM: completeness test),
  --limit N (first N scans only), --force (ignore high load).
Output (current directory): candidates.csv, null.csv (quiet-Sun pseudo-sources: false alarm rate),
  inject.csv (with --inject), spectra.csv.gz (spectrum of every source: one row per source and channel;
  --no-spectra to skip), summary.txt, plots/*.png.

Method (see the report "Поиск циклотронных линий в данных РАТАН-600"):
  1. relative calibration of every channel by the quiet Sun (off-disk background removed, disk level -> TQSUN);
  2. local sources: common centres for all channels, found on the high-frequency channels; widths =
     beam(f) (+) intrinsic size; fluxes by robust linear least squares at every frequency (no hand-made borders);
  3. smooth continuum in ln f (robust polynomial), residual in units of noise, matched filter of several widths;
  4. rejection: features at the same frequency in most sources of the scan or in quiet-Sun pseudo-sources,
     features that disappear when centres/widths are varied a little; day statistics; harmonics s/(s+1).
"""
import argparse
import csv
import glob
import gzip
import math
import os
import re
import subprocess
import sys
import time

try:
    import numpy as np
except ImportError:
    sys.exit("numpy is required: python3 -m pip install --user numpy")

VERSION = "find_lines 0.3 (2026-12-27)"
DEFAULT_ROOT = "/data/obs/ratan-600/sspc/sun/level1"
WIDTHS = (0.03, 0.05, 0.10, 0.15)          # line FWHM as a fraction of frequency (in ln f)
BEAM_K = 255.0                              # horizontal beam FWHM, arcsec ~ BEAM_K / f[GHz] (0.85" per mm of wavelength)
FWHM2SIG = 1.0 / 2.3548


# ------------------------------------------------------------------ FITS (minimal reader, no astropy needed)
def _read_header(buf, pos):
    h, order = {}, []
    while True:
        block = buf[pos:pos + 2880]
        if len(block) < 2880:
            raise ValueError("FITS: truncated header")
        pos += 2880
        for i in range(0, 2880, 80):
            card = block[i:i + 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                return h, pos
            if card[8:10] != "= " or not key:
                continue
            val = card[10:]
            if val.lstrip().startswith("'"):
                m = re.match(r"\s*'((?:[^']|'')*)'", val)
                v = m.group(1).replace("''", "'").rstrip() if m else ""
            else:
                v = val.split("/")[0].strip()
                if v in ("T", "F"):
                    v = v == "T"
                else:
                    try:
                        v = int(v)
                    except ValueError:
                        try:
                            v = float(v.replace("D", "E"))
                        except ValueError:
                            pass
            h[key] = v
            order.append(key)


def _nbytes(h):
    n = h.get("NAXIS", 0)
    if not n:
        return 0
    size = 1
    for i in range(1, n + 1):
        size *= h.get("NAXIS%d" % i, 0)
    return (size * abs(h.get("BITPIX", 8)) // 8 + h.get("PCOUNT", 0)) * h.get("GCOUNT", 1)


def _pad(n):
    return (n + 2879) // 2880 * 2880


_DT = {8: ">u1", 16: ">i2", 32: ">i4", 64: ">i8", -32: ">f4", -64: ">f8"}
_TF = {"E": (">f4", 4), "D": (">f8", 8), "J": (">i4", 4), "I": (">i2", 2), "K": (">i8", 8), "B": (">u1", 1)}


def _read_table(buf, pos, h):
    nrow, rowlen, nf = h["NAXIS2"], h["NAXIS1"], h.get("TFIELDS", 0)
    raw = np.frombuffer(buf, dtype=np.uint8, count=nrow * rowlen, offset=pos).reshape(nrow, rowlen)
    out, off = {}, 0
    for i in range(1, nf + 1):
        name = str(h.get("TTYPE%d" % i, "COL%d" % i)).strip().lower()
        m = re.match(r"(\d*)([A-Z])", str(h.get("TFORM%d" % i, "")).strip())
        if not m:
            raise ValueError("FITS: unknown TFORM %s" % h.get("TFORM%d" % i))
        rep, code = int(m.group(1) or 1), m.group(2)
        if code == "A":
            out[name] = [bytes(r[off:off + rep]).decode("ascii", "replace").strip() for r in raw]
            off += rep
            continue
        if code not in _TF:
            off += rep * {"L": 1, "X": 1, "C": 8, "M": 16, "P": 8, "Q": 16}.get(code, 1)
            continue
        dt, sz = _TF[code]
        col = np.frombuffer(raw[:, off:off + rep * sz].tobytes(), dtype=dt).reshape(nrow, rep)
        out[name] = col[:, 0].astype(float) if rep == 1 else col.astype(float)
        off += rep * sz
    return out


def read_scan(path):
    """-> dict(freq, tqsun, I, V [chan, x] float64, x arcsec, R, az, date, time, level, header)."""
    with open(path, "rb") as f:
        buf = f.read()
    if buf[:2] == b"\x1f\x8b":
        buf = gzip.decompress(buf)
    h, pos = _read_header(buf, 0)
    if h.get("NAXIS") != 3 or h.get("NAXIS2") != 2:
        raise ValueError("not a RATAN scan (expected channels x 2 x points)")
    nx, nch = h["NAXIS1"], h["NAXIS3"]
    cube = np.frombuffer(buf, dtype=_DT[h["BITPIX"]], count=nx * 2 * nch, offset=pos).astype(float)
    cube = cube.reshape(nch, 2, nx) * h.get("BSCALE", 1.0) + h.get("BZERO", 0.0)
    pos += _pad(_nbytes(h))
    table = None
    while pos + 2880 <= len(buf):
        x, p2 = _read_header(buf, pos)
        if str(x.get("XTENSION", "")).strip().upper() == "BINTABLE":
            t = _read_table(buf, p2, x)
            named = str(x.get("EXTNAME", "")).strip().lower() == "scan_params"
            if "freq" in t and (named or table is None):
                table = t
            if named:
                break
        pos = p2 + _pad(_nbytes(x))
    if table is None:
        raise ValueError("no binary table with FREQ")
    freq = np.asarray(table["freq"], float)
    tq = np.asarray(table.get("tqsun", np.zeros(nch)), float)
    if len(freq) != nch:
        raise ValueError("table rows %d != channels %d" % (len(freq), nch))
    name = os.path.basename(path)
    level2 = bool(re.search(r"_out\.fits", name, re.I))
    a, b = cube[:, 0, :], cube[:, 1, :]
    if level2:
        I, V = a.copy(), b.copy()
    else:                       # SSPC level1: plane 0 = right, 1 = left circular polarization (IDL rat_read.pro)
        I, V = (a + b) / 2.0, (a - b) / 2.0
    o = np.argsort(freq)
    x = (np.arange(nx) + 1 - float(h.get("CRPIX1", (nx + 1) / 2.0))) * float(h.get("CDELT1", 1.0))
    return dict(freq=freq[o], tqsun=tq[o], I=I[o], V=V[o], x=x, R=float(h.get("SOLAR_R", 960.0) or 960.0),
                az=float(h.get("AZIMUTH", 0.0) or 0.0), date=str(h.get("DATE-OBS", "")).replace("/", "-"),
                time=str(h.get("TIME-OBS", "")), level="level2" if level2 else "level1", header=h, path=path)


def parse_name(name):
    m = re.match(r"^(\d{4})-?(\d{2})-?(\d{2})_(\d{2})(\d{2})(\d{2})_([A-Za-z]+[+-]?\d*(?:\.\d+)?)(_out)?\.fits(\.gz)?$", name, re.I)
    if not m:
        return None
    return dict(day="%s-%s-%s" % m.group(1, 2, 3), time="%s:%s:%s" % m.group(4, 5, 6), tag=m.group(7))


# ------------------------------------------------------------------ robust helpers
def mad(v):
    v = v[np.isfinite(v)]
    return 1.4826 * float(np.median(np.abs(v - np.median(v)))) if len(v) else float("nan")


def running_median(y, win, mask=None):
    """median of y in a window of `win` points (odd), ignoring masked points (True = exclude)."""
    n, h = len(y), max(1, win // 2)
    z = y.astype(float).copy()
    if mask is not None:
        z[mask] = np.nan
    pad = np.concatenate([np.full(h, np.nan), z, np.full(h, np.nan)])
    stride = pad.strides[0]
    w = np.lib.stride_tricks.as_strided(pad, shape=(n, 2 * h + 1), strides=(stride, stride))
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out = np.nanmedian(w, axis=1)
    bad = ~np.isfinite(out)
    if bad.any():
        out[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), out[~bad]) if (~bad).any() else 0.0
    return out


def huber_lstsq(A, y, w=None, iters=4, k=1.5):
    """weighted robust least squares; -> coef, cov, residual-scale."""
    w0 = np.ones(len(y)) if w is None else w
    ww = w0.copy()
    coef = cov = None
    s = 1.0
    for _ in range(iters):
        sw = np.sqrt(ww)
        coef, *_ = np.linalg.lstsq(A * sw[:, None], y * sw, rcond=None)
        r = (y - A @ coef) * np.sqrt(w0)
        s = mad(r) or 1e-12
        u = np.abs(r) / (k * s)
        ww = w0 * np.where(u <= 1, 1.0, 1.0 / np.maximum(u, 1e-12))
    sw = np.sqrt(ww)
    Aw = A * sw[:, None]
    try:
        cov = np.linalg.pinv(Aw.T @ Aw) * s * s
    except np.linalg.LinAlgError:
        cov = np.full((A.shape[1], A.shape[1]), np.nan)
    return coef, cov, s


# ------------------------------------------------------------------ calibration and sources
def beam(f):
    return BEAM_K / np.asarray(f, float)


def calibrate(sc):
    """quiet-Sun relative calibration; adds Ic, Vc, noise per channel, good mask."""
    x, R = sc["x"], sc["R"]
    off = np.abs(x) > 1.2 * R
    disk = np.abs(x) < 0.6 * R
    nch = len(sc["freq"])
    Ic, Vc = np.zeros_like(sc["I"]), np.zeros_like(sc["V"])
    qs, noise, good = np.zeros(nch), np.zeros(nch), np.ones(nch, bool)
    for c in range(nch):
        i, v = sc["I"][c], sc["V"][c]
        b_i = np.median(i[off]) if off.sum() > 10 else 0.0
        b_v = np.median(v[off]) if off.sum() > 10 else 0.0
        i, v = i - b_i, v - b_v
        q = np.percentile(i[disk], 40) if disk.sum() > 10 else np.nan
        if not np.isfinite(q) or q <= 0:
            good[c] = False
            q = 1.0
        k = sc["tqsun"][c] / q if sc["tqsun"][c] > 0 else 1.0 / q
        Ic[c], Vc[c], qs[c] = i * k, v * k, q
        d = np.diff(Ic[c][disk]) if disk.sum() > 10 else np.diff(Ic[c])
        noise[c] = mad(d) / math.sqrt(2) if len(d) else np.nan
    lvl = np.array([np.median(Ic[c][disk]) if disk.sum() > 10 else 1.0 for c in range(nch)])
    rel = noise / np.maximum(np.abs(lvl), 1e-12)
    med = np.nanmedian(rel[good]) if good.any() else np.nan
    good &= np.isfinite(rel) & (rel < 5 * med)
    sc.update(Ic=Ic, Vc=Vc, qs=qs, noise=noise, good=good, unit="K" if (sc["tqsun"] > 0).any() else "quiet Sun = 1")
    return sc


def background(sc):
    """smooth quiet profile along the scan (running median, sources masked) -> excess map E (chan, x)."""
    step = abs(sc["x"][1] - sc["x"][0]) if len(sc["x"]) > 1 else 1.0
    E = np.zeros_like(sc["Ic"])
    for c, f in enumerate(sc["freq"]):
        win = int(max(300.0, 4 * beam(f)) / step) | 1
        y = sc["Ic"][c]
        bg = running_median(y, win)
        s = sc["noise"][c] if np.isfinite(sc["noise"][c]) and sc["noise"][c] > 0 else mad(y - bg)
        bg = running_median(y, win, mask=(y - bg) > 3 * s)
        E[c] = y - bg
    sc["E"] = E
    return sc


def find_centres(sc, nmax=15, snr=5.0):
    """source centres from the high-frequency channels (narrow beam)."""
    f, good = sc["freq"], sc["good"]
    hi = good & (f >= np.percentile(f[good], 60))
    if hi.sum() < 3:
        hi = good
    z = np.array([sc["E"][c] / max(sc["noise"][c], 1e-12) for c in np.flatnonzero(hi)])
    D = np.median(z, axis=0)
    step = abs(sc["x"][1] - sc["x"][0])
    bw = float(np.median(beam(f[hi])))
    k = max(1, int(0.5 * bw / step))
    ker = np.exp(-0.5 * (np.arange(-3 * k, 3 * k + 1) / k) ** 2)
    Ds = np.convolve(D, ker / ker.sum(), mode="same")
    s0 = mad(Ds[np.abs(sc["x"]) < sc["R"]]) or 1.0
    cand = [i for i in range(1, len(Ds) - 1) if Ds[i] >= Ds[i - 1] and Ds[i] > Ds[i + 1]
            and Ds[i] > snr * s0 and abs(sc["x"][i]) < 1.05 * sc["R"]]
    cand.sort(key=lambda i: -Ds[i])
    sep = 1.2 * bw
    out = []
    for i in cand:
        if all(abs(sc["x"][i] - sc["x"][j]) > sep for j in out):
            out.append(i)
        if len(out) >= nmax:
            break
    centres = sorted(float(sc["x"][i]) for i in out)
    return centres, bw


def align(sc, max_shift=30.0):
    """shift of every channel along the scan against the high-frequency profile (pointing / feed offsets);
    -> sc["dx"] (arcsec, to be added to the source centres in that channel)."""
    f, good, x = sc["freq"], sc["good"], sc["x"]
    step = abs(x[1] - x[0])
    hi = np.flatnonzero(good & (f >= np.percentile(f[good], 60)))
    ref = np.median(np.array([sc["E"][c] / max(sc["noise"][c], 1e-12) for c in hi]), axis=0)
    disk = np.abs(x) < 1.05 * sc["R"]
    n = int(max_shift / step)
    dx = np.zeros(len(f))
    for c in np.flatnonzero(good):
        b = max(beam(f[c]), 1e-6)
        k = max(1, int(0.5 * b / step))
        ker = np.exp(-0.5 * (np.arange(-3 * k, 3 * k + 1) / k) ** 2)
        r = np.convolve(ref, ker / ker.sum(), mode="same")[disk]
        y = sc["E"][c][disk]
        best, bs = -np.inf, 0
        for sft in range(-n, n + 1):
            v = float(np.dot(np.roll(r, sft), y))
            if v > best:
                best, bs = v, sft
        # parabolic refinement
        dx[c] = bs * step
    med = np.median(dx[good])
    sc["dx"] = dx - med
    return sc


def gauss(x, c, w):
    return np.exp(-0.5 * ((x - c) / (w * FWHM2SIG)) ** 2)


def fit_sizes(sc, centres):
    """intrinsic size of each source (arcsec FWHM), by a grid fit on the high-frequency channels."""
    f, good = sc["freq"], sc["good"]
    hi = np.flatnonzero(good & (f >= np.percentile(f[good], 60)))
    sizes = [20.0] * len(centres)
    grid = [0.0, 10.0, 20.0, 30.0, 45.0, 60.0, 80.0, 110.0]
    for _ in range(2):
        for j in range(len(centres)):
            best = (np.inf, sizes[j])
            for s in grid:
                trial = list(sizes)
                trial[j] = s
                chi = 0.0
                for c in hi:
                    S, _, res = fit_channel(sc, c, sc["E"][c], centres, trial)
                    chi += res
                if chi < best[0]:
                    best = (chi, s)
            sizes[j] = best[1]
    return sizes


def fit_channel(sc, c, y, centres, sizes, shift=0.0, wscale=1.0):
    """fluxes of all sources in channel c (integral, unit*arcsec) by robust least squares; -> flux, err, chi."""
    x, f = sc["x"], sc["freq"][c]
    shift = shift + float(sc.get("dx", np.zeros(c + 1))[c])
    b = beam(f)
    ws = [math.sqrt(b * b + s * s) * wscale for s in sizes]
    lo = min(cc + shift - 3 * w for cc, w in zip(centres, ws))
    hi = max(cc + shift + 3 * w for cc, w in zip(centres, ws))
    m = (x > lo) & (x < hi)
    if m.sum() < len(centres) + 4:
        return np.full(len(centres), np.nan), np.full(len(centres), np.nan), np.inf
    xx = x[m]
    A = np.column_stack([gauss(xx, cc + shift, w) for cc, w in zip(centres, ws)] + [np.ones(m.sum()), (xx - xx.mean()) / 1000.0])
    coef, cov, s = huber_lstsq(A, y[m])
    k = np.array([w * FWHM2SIG * math.sqrt(2 * math.pi) for w in ws])
    flux = coef[:len(centres)] * k
    err = np.sqrt(np.abs(np.diag(cov)[:len(centres)])) * k
    chi = float(np.sum(((y[m] - A @ coef) / max(sc["noise"][c], 1e-12)) ** 2))
    return flux, err, chi


def spectra(sc, centres, sizes, shift=0.0, wscale=1.0):
    nch, n = len(sc["freq"]), len(centres)
    FI, EI, FV, EV = (np.full((n, nch), np.nan) for _ in range(4))
    for c in range(nch):
        if not sc["good"][c]:
            continue
        FI[:, c], EI[:, c], _ = fit_channel(sc, c, sc["E"][c], centres, sizes, shift, wscale)
        FV[:, c], EV[:, c], _ = fit_channel(sc, c, sc["Vc"][c] - np.median(sc["Vc"][c]), centres, sizes, shift, wscale)
    return FI, EI, FV, EV


def _peak_in(x, Es, lo, hi):
    """maximum of Es on [lo, hi], refined by a parabola through 3 points -> (height, position) or None."""
    idx = np.flatnonzero((x >= lo) & (x <= hi))
    if len(idx) < 3:
        return None
    i = int(idx[np.argmax(Es[idx])])
    pk, xp = Es[i], x[i]
    if 0 < i < len(x) - 1:
        y0, y1, y2 = Es[i - 1], Es[i], Es[i + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            d = max(-0.5, min(0.5, 0.5 * (y0 - y2) / den))
            pk, xp = y1 - 0.25 * (y0 - y2) * d, x[i] + d * (x[1] - x[0])
    return pk, xp


def peak_spectra(sc, centres, shift=0.0, smooth=1.0, drift=0.5, track=0.15):
    """height of the local maximum of every source in every channel. The beam maximum wanders from channel to
    channel: pass 1 looks for the maximum in a window +-drift*beam(f) around the centre (not past halfway to the
    neighbouring source); a smooth curve x_peak(ln f) (robust quadratic) is fitted through the positions found;
    pass 2 measures the height within +-track*beam(f) of that curve, so the peak follows the drift but does not
    jump between neighbouring humps. The scan is smoothed by a boxcar of smooth*beam/4; the position is refined by
    a parabola through 3 points; V is taken at the position of the I peak. -> PI, PE, PV, PVE, XP (n, nch)."""
    x, f = sc["x"], sc["freq"]
    step = abs(x[1] - x[0])
    n, nch = len(centres), len(f)
    PI, PE, PV, PVE, XP = (np.full((n, nch), np.nan) for _ in range(5))
    dxs = sc.get("dx", np.zeros(nch))
    Es, Vs, ns = {}, {}, np.full(nch, np.nan)
    for c in range(nch):
        if not sc["good"][c]:
            continue
        k = max(0, int(smooth * 0.25 * float(beam(f[c])) / step))
        ker = np.ones(2 * k + 1) / (2 * k + 1)
        Es[c] = np.convolve(sc["E"][c], ker, mode="same")
        Vs[c] = np.convolve(sc["Vc"][c] - np.median(sc["Vc"][c]), ker, mode="same")
        ns[c] = sc["noise"][c] / math.sqrt(2 * k + 1)

    def limits(cs, j, c0, half):
        lo, hi = c0 - half, c0 + half
        if j > 0:
            lo = max(lo, 0.5 * (c0 + cs[j - 1]))
        if j < n - 1:
            hi = min(hi, 0.5 * (c0 + cs[j + 1]))
        return lo, hi

    u = np.log(f)
    for j in range(n):
        # pass 1: free search; positions relative to the (aligned) centre
        off = np.full(nch, np.nan)
        for c in Es:
            cs = [cc + shift + float(dxs[c]) for cc in centres]
            b = float(beam(f[c]))
            r = _peak_in(x, Es[c], *limits(cs, j, cs[j], max(drift * b, 2 * step)))
            if r is not None:
                off[c] = r[1] - cs[j]
        ok = np.isfinite(off)
        trend = np.zeros(nch)
        if ok.sum() >= 8:
            A = np.vander(u - u[ok].mean(), 3)
            coef, _, _ = huber_lstsq(A[ok], off[ok])
            trend = A @ coef
        # pass 2: around the smooth drift curve
        for c in Es:
            cs = [cc + shift + float(dxs[c]) for cc in centres]
            b = float(beam(f[c]))
            lo, hi = limits(cs, j, cs[j] + trend[c], max(track * b, 2 * step))
            r = _peak_in(x, Es[c], lo, hi)
            if r is None:
                continue
            PI[j, c], PE[j, c], XP[j, c] = r[0], ns[c], r[1]
            PV[j, c], PVE[j, c] = np.interp(r[1], x, Vs[c]), ns[c]
    return PI, PE, PV, PVE, XP


# ------------------------------------------------------------------ continuum, residual, detector
def channel_noise(S, ok, win=9):
    """channel-to-channel scatter of a spectrum: local MAD of the second difference (smooth trends removed)."""
    idx = np.flatnonzero(ok)
    e = np.full(len(S), np.nan)
    if len(idx) < 5:
        return e
    y = S[idx]
    d2 = np.full(len(y), np.nan)
    d2[1:-1] = y[1:-1] - 0.5 * (y[:-2] + y[2:])
    a = np.abs(d2) / math.sqrt(1.5)
    h = win // 2
    loc = np.array([np.nanmedian(a[max(0, i - h):i + h + 1]) for i in range(len(y))]) * 1.4826
    loc[~np.isfinite(loc)] = np.nanmedian(loc)
    e[idx] = loc
    return e


def continuum(f, S, E, deg=4):
    ok = np.isfinite(S) & np.isfinite(E) & (E > 0)
    if ok.sum() < deg + 6:
        return None, None
    # noise for a narrow line = channel-to-channel scatter; the fit error (mostly a smooth model mismatch)
    # enters with a small weight
    En = channel_noise(S, ok)
    E = np.where(ok, np.sqrt(np.nan_to_num(En) ** 2 + (0.3 * E) ** 2), E)
    ok &= E > 0
    u = np.log(f)
    uu = (u - u[ok].mean()) / (np.ptp(u[ok]) / 2 or 1.0)
    A = np.vander(uu, deg + 1)
    coef, _, _ = huber_lstsq(A[ok], S[ok], w=1.0 / E[ok] ** 2)
    C = A @ coef
    r = np.full(len(f), np.nan)
    r[ok] = (S[ok] - C[ok]) / E[ok]
    sc_ = mad(r[ok])
    r /= max(sc_, 1.0)                  # noise estimated too low -> inflate; never shrink
    return C, r


def detect(f, r, thr, widths=WIDTHS):
    """matched filter on the residual r(f); -> list of (f0, width, signif, nch, sign)."""
    ok = np.isfinite(r)
    u = np.log(f)
    hits = []
    for w in widths:
        sg = w * FWHM2SIG
        lo, hi = u[ok].min(), u[ok].max()
        for i in np.flatnonzero(ok):
            if u[i] - lo < w / 2 or hi - u[i] < w / 2:      # the continuum is not reliable at the edges
                continue
            g = np.exp(-0.5 * ((u[ok] - u[i]) / sg) ** 2)
            nchan = int(np.sum(np.abs(u[ok] - u[i]) < w / 2))
            if nchan < 3:
                continue
            S = float(np.sum(r[ok] * g) / math.sqrt(np.sum(g * g)))
            if abs(S) >= thr:
                hits.append((float(f[i]), w, S, nchan))
    hits.sort(key=lambda h: -abs(h[2]))
    out = []
    for h in hits:                      # one detection per feature: the strongest width / centre
        if all(abs(math.log(h[0] / o[0])) > max(h[1], o[1]) or (h[2] > 0) != (o[2] > 0) for o in out):
            out.append(h)
    return out


def line_amp(f, S, C, E, f0, w):
    g = np.exp(-0.5 * ((np.log(f) - math.log(f0)) / (w * FWHM2SIG)) ** 2)
    ok = np.isfinite(S) & np.isfinite(C) & np.isfinite(E) & (E > 0)
    A = np.sum(((S - C) * g / E ** 2)[ok]) / max(np.sum((g * g / E ** 2)[ok]), 1e-30)
    c0 = np.interp(math.log(f0), np.log(f[ok]), C[ok])
    return float(A / c0) if c0 else float("nan")


def inversions(f, V, E):
    ok = np.isfinite(V) & np.isfinite(E) & (E > 0)
    idx = np.flatnonzero(ok)
    out = []
    for a, b in zip(idx[:-1], idx[1:]):
        if V[a] * V[b] < 0 and abs(V[a]) > 3 * E[a] and abs(V[b]) > 3 * E[b]:
            out.append(math.sqrt(f[a] * f[b]))
    return out


def flatfield(f, spec, use):
    """common channel ripple of the scan: median of S/continuum over the OTHER unblended sources (at least 3),
    so that a line of one source neither cancels itself nor leaks into its neighbours. Spectra divided by it.
    spec = (FI, EI, FV, EV); use = indices of the unblended sources. -> corrected spec, mean ripple (or None)."""
    import warnings
    FI, EI, FV, EV = (a.copy() for a in spec)
    rat = {}
    for j in use:
        C, _ = continuum(f, FI[j], EI[j])
        if C is not None:
            with np.errstate(all="ignore"):
                rat[j] = FI[j] / C
    if len(rat) < 4:
        return spec, None
    flats = []
    for j in range(FI.shape[0]):
        others = [rat[k] for k in rat if k != j]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fl = np.nanmedian(np.array(others), axis=0)
        fl = np.where(np.isfinite(fl) & (fl > 0.5) & (fl < 2.0), fl, 1.0)
        FI[j], EI[j], FV[j], EV[j] = FI[j] / fl, EI[j] / fl, FV[j] / fl, EV[j] / fl
        flats.append(fl)
    return (FI, EI, FV, EV), np.mean(flats, axis=0)


# ------------------------------------------------------------------ one scan
def analyse(sc, thr, inject=None, rng=None, min_amp=0.03):
    calibrate(sc)
    background(sc)
    centres, bw = find_centres(sc)
    res = dict(sources=[], cands=[], nulls=[], inj=[], bw=bw)
    if centres:
        align(sc)
    if not centres:
        return res
    sizes = fit_sizes(sc, centres)
    # quiet-Sun pseudo-sources: disk points far from every source, fitted together with the real ones
    nulls = []
    for xn in np.linspace(-0.8 * sc["R"], 0.8 * sc["R"], 17):
        if all(abs(xn - c) > max(4 * bw, 1.5 * float(beam(sc["freq"].min()))) for c in centres + nulls):
            nulls.append(float(xn))
        if len(nulls) >= 3:
            break
    allc, alls = centres + nulls, sizes + [0.0] * len(nulls)
    order = np.argsort(allc)
    allc, alls = [allc[i] for i in order], [alls[i] for i in order]
    isnull = [c in nulls for c in allc]
    f = sc["freq"]
    fmin = float(f.min())
    unbl = [j for j, c in enumerate(allc) if not isnull[j] and all(abs(c - o) >= 0.8 * beam(fmin) for k, o in enumerate(allc) if k != j and not isnull[k])]
    raw = spectra(sc, allc, alls)
    # instrumental channels from the raw spectra (before the ripple correction can hide them)
    rr = []
    for j in range(len(allc)):
        if not isnull[j]:
            C0, r0 = continuum(f, raw[0][j], raw[1][j])
            if C0 is not None:
                rr.append(np.abs(r0))
    badch = np.zeros(len(f), bool)
    if len(rr) >= 3:
        with np.errstate(invalid="ignore"):
            badch = np.nanmean(np.array(rr) > 3, axis=0) >= 0.5
    # channels shifted along the scan by more than 3/4 of the beam, or with a noise 2.5 times the usual
    lvl = np.array([np.median(np.abs(sc["Ic"][c][np.abs(sc["x"]) < 0.6 * sc["R"]])) for c in range(len(f))])
    reln = sc["noise"] / np.maximum(lvl, 1e-12)
    badch |= np.abs(sc.get("dx", np.zeros(len(f)))) > 0.75 * beam(f)
    badch |= reln > 2.5 * np.nanmedian(reln[sc["good"]])
    (FI, EI, FV, EV), flat = flatfield(f, raw, unbl)
    if flat is not None:                        # pseudo-sources keep their raw spectra
        for j in range(len(allc)):
            if isnull[j]:
                FI[j], EI[j], FV[j], EV[j] = raw[0][j], raw[1][j], raw[2][j], raw[3][j]
    res["flat"] = flat
    variants = [flatfield(f, spectra(sc, allc, alls, shift=d, wscale=k), unbl)[0]
                for d, k in ((0.15 * bw, 1.0), (-0.15 * bw, 1.0), (0.0, 0.85), (0.0, 1.15))]
    # second method: height of the local maximum (window follows the wandering beam maximum)
    PI, PE, PV, PVE, XP = peak_spectra(sc, allc)
    praw = (PI, PE, PV, PVE)
    (PI, PE, PV, PVE), _ = flatfield(f, praw, unbl)
    for j in range(len(allc)):
        if isnull[j]:
            PI[j], PE[j], PV[j], PVE[j] = praw[0][j], praw[1][j], praw[2][j], praw[3][j]
    pvariants = [flatfield(f, peak_spectra(sc, allc, shift=d, smooth=k)[:4], unbl)[0]
                 for d, k in ((0.15 * bw, 1.0), (-0.15 * bw, 1.0), (0.0, 0.5), (0.0, 2.0))]
    methods = (("integral", (FI, EI, FV, EV), variants), ("peak", (PI, PE, PV, PVE), pvariants))
    i10 = int(np.argmin(np.abs(f - 10.0)))
    resid = {}                                  # residual of I per real source, for the channel-anomaly rule
    num = {}
    for j in range(len(allc)):
        if not isnull[j]:
            num[j] = len(num)
    for method, (MI, MEI, MV, MEV), mvariants in methods:
        for j, (xc, sz) in enumerate(zip(allc, alls)):
            blend = any(abs(xc - o) < 0.8 * beam(f.min()) for o in allc if o != xc and not isnull[allc.index(o)])
            if not isnull[j] and method == "integral":
                res["sources"].append(dict(x=xc, size=sz, null=False, flux10=FI[j, i10], blend=blend))
            CI = None
            for pol, S, E, vi in (("I", MI[j], MEI[j], 0), ("V", MV[j], MEV[j], 2)):
                C, r = continuum(f, S, E)
                if C is None:
                    continue
                if pol == "I":
                    CI = C
                if pol == "I" and not isnull[j] and method == "integral":
                    resid[j] = r
                for f0, w, sig, nchan in detect(f, r, thr):
                    stable = True
                    for var in mvariants:
                        Cv, rv = continuum(f, var[vi][j], var[vi + 1][j])
                        if Cv is None:
                            stable = False
                            break
                        near = [h for h in detect(f, rv, 0.6 * thr) if abs(math.log(h[0] / f0)) < w / 2 and (h[2] > 0) == (sig > 0)]
                        if not near:
                            stable = False
                            break
                    if pol == "I":
                        kind, amp = ("emission" if sig > 0 else "absorption"), line_amp(f, S, C, E, f0, w)
                    else:               # V: sign of the excess; amplitude relative to the I continuum
                        kind = "V-positive" if sig > 0 else "V-negative"
                        amp = line_amp(f, S, C, E, f0, w) * (np.interp(math.log(f0), np.log(f), C) /
                                                              np.interp(math.log(f0), np.log(f), CI)) if CI is not None else float("nan")
                    if np.isfinite(amp) and abs(amp) < min_amp:
                        continue        # too weak against the I continuum to be a line worth checking
                    row = dict(src=num.get(j, -1), x=xc, size=sz, pol=pol, method=method, kind=kind, f=f0, w=w,
                               sig=sig, nch=nchan, amp=amp, stable=stable, blend=blend,
                               flux10=FI[j, i10], null=isnull[j], spec=(f, S, E, C))
                    (res["nulls"] if isnull[j] else res["cands"]).append(row)
                if pol == "V" and not isnull[j] and method == "integral":
                    for fi in inversions(f, S, E):
                        res["cands"].append(dict(src=num.get(j, -1), x=xc, size=sz, pol="V", method=method, kind="inversion", f=fi,
                                                 w=0.0, sig=0.0, nch=0, amp=float("nan"), stable=True, blend=blend,
                                                 flux10=FI[j, i10], null=False, spec=None))
                if inject and pol == "I" and not isnull[j] and rng is not None:
                    amp, w = inject
                    ok = np.flatnonzero(np.isfinite(S))
                    if len(ok) > 10:
                        lo, hi = math.log(f[ok].min()) + w, math.log(f[ok].max()) - w
                        if hi > lo:
                            f0 = math.exp(rng.uniform(lo, hi))
                            g = np.exp(-0.5 * ((np.log(f) - math.log(f0)) / (w * FWHM2SIG)) ** 2)
                            Ci, ri = continuum(f, S + amp * C * g, E)
                            hit = Ci is not None and any(abs(math.log(h[0] / f0)) < w / 2 and h[2] > 0 for h in detect(f, ri, thr))
                            snr_true = float(amp * np.interp(math.log(f0), np.log(f[ok]), C[ok]) /
                                             np.interp(math.log(f0), np.log(f[ok]), E[ok]))
                            res["inj"].append(dict(src=num.get(j, -1), method=method, f=f0, amp=amp, w=w, found=bool(hit),
                                                   snr_channel=snr_true))
    # channel anomaly: |residual| > 3 sigma in half of the sources or more -> instrumental channel in this scan
    nsrc = len(res["sources"])
    if len(resid) >= 3:
        Rm = np.abs(np.array(list(resid.values())))
        with np.errstate(invalid="ignore"):
            badch |= np.nanmean(Rm > 3, axis=0) >= 0.5
    res["badch"] = [float(v) for v in f[badch]]
    # spectra of the real sources as used by the detector (after the ripple correction), for spectra.csv.gz
    res["spec"] = dict(f=f, good=sc["good"], bad=badch, dx=sc.get("dx", np.zeros(len(f))),
                       src=[dict(n=num[j], x=allc[j], size=alls[j], FI=FI[j], EI=EI[j], FV=FV[j], EV=EV[j],
                                 PI=PI[j], PV=PV[j], XP=XP[j])
                            for j in range(len(allc)) if not isnull[j]])
    u = np.log(f)
    real = [c for c in res["cands"] if c["kind"] != "inversion"]
    for c in real:
        same = {o["src"] for o in real if o["method"] == c["method"] and o["src"] != c["src"] and o["pol"] == c["pol"] and o["kind"] == c["kind"]
                and abs(math.log(o["f"] / c["f"])) < max(o["w"], c["w"]) / 2}
        innull = any(o["method"] == c["method"] and o["pol"] == c["pol"] and o["kind"] == c["kind"] and abs(math.log(o["f"] / c["f"])) < max(o["w"], c["w"]) / 2
                     for o in res["nulls"])
        # flux exchange between neighbours: opposite-sign feature at the same frequency in a source within 3 beams
        swap = any(o["method"] == c["method"] and o["src"] != c["src"] and o["pol"] == c["pol"] and o["kind"] != c["kind"]
                   and abs(o["x"] - c["x"]) < 1.5 * beam(c["f"]) + (c["size"] + o["size"]) / 2
                   and abs(math.log(o["f"] / c["f"])) < max(o["w"], c["w"]) / 2 for o in real)
        inwin = np.abs(u - math.log(c["f"])) < max(c["w"], 0.02) / 2
        onbad = bool(badch[inwin].any())
        c["common"] = innull or swap or onbad or (nsrc >= 3 and len(same) >= max(2, (nsrc - 1) / 2))
    for c in res["nulls"]:
        c.setdefault("common", False)
    for c in res["cands"]:
        c.setdefault("common", False)
        c["harmonic"], c["B_kG"] = "", ""
    # found by both methods (integral and peak) at the same frequency in the same source
    for c in real:
        c["both"] = any(o["method"] != c["method"] and o["src"] == c["src"] and o["pol"] == c["pol"] and o["kind"] == c["kind"]
                        and abs(math.log(o["f"] / c["f"])) < max(o["w"], c["w"]) for o in real)
    for c in res["cands"] + res["nulls"]:
        c.setdefault("both", False)
    # harmonics s/(s+1) among good emission lines of one source
    em = [c for c in real if c["kind"] == "emission" and not c["common"] and c["method"] == "integral"]
    for a in em:
        for b in em:
            if a is b or a["src"] != b["src"] or b["f"] <= a["f"]:
                continue
            for s in (2, 3, 4, 5):
                if abs(b["f"] / a["f"] - (s + 1.0) / s) < 0.04 * (s + 1.0) / s:
                    B = a["f"] / (2.8 * s)
                    a["harmonic"] = "s=%d with %.2f GHz" % (s, b["f"])
                    b["harmonic"] = "s=%d with %.2f GHz" % (s + 1, a["f"])
                    a["B_kG"] = b["B_kG"] = "%.3f" % B
    return res


# ------------------------------------------------------------------ files and modes
def list_files(root, d0, d1):
    out = []
    y0, y1 = int(d0[:4]), int(d1[:4])
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            dd = os.path.join(root, "%04d" % y, "%02d" % m)
            if not os.path.isdir(dd):
                continue
            for p in sorted(glob.glob(os.path.join(dd, "*.fits")) + glob.glob(os.path.join(dd, "*.fits.gz"))):
                n = parse_name(os.path.basename(p))
                if n and d0 <= n["day"] <= d1 and re.match(r"sun", n["tag"], re.I):
                    out.append((n["day"], n["time"], p))
    return sorted(out)


def be_nice():
    try:
        os.nice(19)
    except OSError:
        pass
    try:
        subprocess.call(["ionice", "-c2", "-n7", "-p", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def load_ok(force):
    try:
        la = os.getloadavg()[0]
    except OSError:
        return True
    n = os.cpu_count() or 1
    print("load %.2f on %d cpu" % (la, n))
    if la > 1.5 * n and not force:
        print("load is high: not starting (use --force to ignore)")
        return False
    return True


SPEC_FIELDS = ["day", "time", "file", "level", "az", "src", "x_arcsec", "size_arcsec", "blend", "f_ghz", "I", "I_err",
               "V", "V_err", "I_peak", "V_peak", "x_peak_arcsec", "chan_ok", "chan_dx_arcsec", "unit"]


def spec_rows(day, tm, path, sc, res):
    """rows of spectra.csv.gz: one per source and channel (fluxes = integral over the source, unit x arcsec)."""
    sp = res.get("spec")
    if not sp:
        return []
    out = []
    blend = dict((s["x"], s["blend"]) for s in res["sources"])
    g = lambda v: "%.5g" % v if np.isfinite(v) else ""
    for s in sp["src"]:
        for c, fr in enumerate(sp["f"]):
            out.append([day, tm, os.path.basename(path), sc["level"], "%g" % sc["az"], s["n"], "%.0f" % s["x"], "%.0f" % s["size"],
                        int(blend.get(s["x"], False)), "%.4f" % fr, g(s["FI"][c]), g(s["EI"][c]), g(s["FV"][c]), g(s["EV"][c]),
                        g(s["PI"][c]), g(s["PV"][c]), "%.1f" % s["XP"][c] if np.isfinite(s["XP"][c]) else "",
                        int(bool(sp["good"][c]) and not bool(sp["bad"][c])), "%.1f" % sp["dx"][c], sc["unit"]])
    return out


FIELDS = ["day", "time", "file", "level", "az", "src", "x_arcsec", "size_arcsec", "pol", "method", "kind", "f_ghz", "fwhm_pct",
          "amp_rel", "signif", "n_ch", "stable", "common", "both", "blend", "day_scans", "day_scans_same_f", "harmonic", "B_kG",
          "flux10"]


def rowfmt(day, tm, path, sc, c):
    return dict(day=day, time=tm, file=os.path.basename(path), level=sc["level"], az="%g" % sc["az"], src=c["src"],
                x_arcsec="%.0f" % c["x"], size_arcsec="%.0f" % c["size"], pol=c["pol"], method=c.get("method", "integral"), kind=c["kind"], f_ghz="%.3f" % c["f"],
                fwhm_pct="%.0f" % (100 * c["w"]), amp_rel="%.3f" % c["amp"] if np.isfinite(c["amp"]) else "",
                signif="%.1f" % c["sig"], n_ch=c["nch"], stable=int(c["stable"]), common=int(c["common"]), both=int(c.get("both", False)), blend=int(c["blend"]),
                day_scans="", day_scans_same_f="", harmonic=c.get("harmonic", ""), B_kG=c.get("B_kG", ""),
                flux10="%.4g" % c["flux10"] if np.isfinite(c["flux10"]) else "")


def mode_check(a):
    print(VERSION)
    print("python", sys.version.split()[0], "numpy", np.__version__)
    try:
        import matplotlib
        print("matplotlib", matplotlib.__version__)
    except ImportError:
        print("matplotlib: not installed (plots off)")
    print("root", a.root, "exists" if os.path.isdir(a.root) else "NOT FOUND")
    if not os.path.isdir(a.root):
        return 1
    years = sorted(d for d in os.listdir(a.root) if re.match(r"^\d{4}$", d))
    print("years", (years[0] + ".." + years[-1]) if years else "none", "(%d)" % len(years))
    day = a.day
    if not day:
        for y in reversed(years):
            months = sorted(d for d in os.listdir(os.path.join(a.root, y)) if re.match(r"^\d{2}$", d))
            fl = list_files(a.root, "%s-%s-01" % (y, months[-1]), "%s-%s-31" % (y, months[-1])) if months else []
            if fl:
                day = fl[-1][0]
                break
    if not day:
        print("no scans found")
        return 1
    files = list_files(a.root, day, day)
    print("day", day, "scans", len(files))
    if not files:
        return 1
    d, tm, p = files[len(files) // 2]
    t0 = time.time()
    sc = read_scan(p)
    print("file", p, "level", sc["level"], "channels", len(sc["freq"]), "freq %.3f..%.3f GHz" % (sc["freq"].min(), sc["freq"].max()),
          "points", len(sc["x"]), "step %.2f arcsec" % abs(sc["x"][1] - sc["x"][0]), "R %.0f" % sc["R"], "az", sc["az"])
    res = analyse(sc, a.thr, min_amp=a.min_amp)
    print("good channels %d of %d, unit: %s" % (sc["good"].sum(), len(sc["good"]), sc["unit"]))
    if "dx" in sc:
        big = [(float(sc["freq"][c]), float(sc["dx"][c])) for c in np.flatnonzero(sc["good"]) if abs(sc["dx"][c]) > 0.3 * beam(sc["freq"][c])]
        print("channel shifts: median |dx| %.1f arcsec; large: %s" % (float(np.median(np.abs(sc["dx"][sc["good"]]))),
              ", ".join("%.2f GHz %+.0f\"" % b for b in big[:12]) or "none"))
    print("sources %d:" % len(res["sources"]), ", ".join("x=%.0f size=%.0f%s" % (s["x"], s["size"], " blend" if s["blend"] else "") for s in res["sources"]))
    for c in sorted(res["cands"], key=lambda c: -abs(c["sig"]))[:15]:
        print("  %-8s %-10s %s src %d x=%5.0f f=%7.3f GHz fwhm=%3.0f%% S=%6.1f amp=%s stable=%d common=%d both=%d %s" % (
            c.get("method", ""), c["kind"], c["pol"], c["src"], c["x"], c["f"], 100 * c["w"], c["sig"],
            "%.3f" % c["amp"] if np.isfinite(c["amp"]) else "-", c["stable"], c["common"], c.get("both", False), c.get("harmonic", "")))
    if res.get("flat") is not None:
        print("common channel ripple removed: rms %.1f%% (from unblended sources)" % (100 * float(np.std(res["flat"]))))
    print("instrumental channels in this scan: %s" % (", ".join("%.2f" % v for v in res.get("badch", [])) or "none"))
    print("null (quiet Sun) detections: %d" % len(res["nulls"]))
    print("time for one scan %.1f s; estimate for %d scans of the day: %.0f s" % (time.time() - t0, len(files), (time.time() - t0) * len(files)))
    print("check done; nothing written")
    return 0


def plot(c, sc, res_spec, path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    f, S, E, C = res_spec
    fig, ax = plt.subplots(2, 1, figsize=(8, 6), sharex=True, gridspec_kw=dict(height_ratios=(2, 1)))
    ax[0].errorbar(f, S, yerr=E, fmt=".", ms=3, lw=0.6, color="0.3")
    ax[0].plot(f, C, color="#1E4FB8")
    ax[0].axvline(c["f"], color="#C2410C", lw=0.8)
    ax[0].set_ylabel(("flux %s, %s x arcsec" if c.get("method") != "peak" else "peak %s, %s") % (c["pol"], sc["unit"]))
    ax[0].set_title("%s  src %d x=%.0f\"  %s, %s %.2f GHz  S=%.1f" % (os.path.basename(sc["path"]), c["src"], c["x"], c.get("method", ""), c["kind"], c["f"], c["sig"]), fontsize=9)
    ax[1].plot(f, (S - C) / E, ".", ms=3, color="0.3")
    ax[1].axhline(0, color="0.6", lw=0.6)
    ax[1].set_xscale("log")
    ax[1].set_xlabel("frequency, GHz")
    ax[1].set_ylabel("residual, sigma")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def mode_run(a):
    print(VERSION, "from", a.d0, "to", a.d1, "root", a.root)
    if not load_ok(a.force):
        return 1
    be_nice()
    files = list_files(a.root, a.d0, a.d1)
    if a.limit:
        files = files[:a.limit]
    print("scans:", len(files))
    if not files:
        return 1
    rng = (np.random.default_rng(12345) if hasattr(np.random, "default_rng") else np.random.RandomState(12345)) if a.inject else None
    inj = tuple(float(v) for v in a.inject.split(",")) if a.inject else None
    rows, nulls, injr, by_day, nscan, nfail = [], [], [], {}, 0, 0
    spf = spw = None
    nspec = 0
    if not a.no_spectra:
        spf = gzip.open("spectra.csv.gz", "wt", newline="")
        spw = csv.writer(spf)
        spw.writerow(SPEC_FIELDS)
    best = []
    t0 = time.time()
    for k, (day, tm, p) in enumerate(files):
        try:
            sc = read_scan(p)
            res = analyse(sc, a.thr, inj, rng, a.min_amp)
        except Exception as e:                  # one bad file must not stop the run
            nfail += 1
            print("  skip %s: %s" % (os.path.basename(p), e))
            continue
        nscan += 1
        by_day.setdefault(day, set()).add(p)
        if spw is not None:
            sr = spec_rows(day, tm, p, sc, res)
            spw.writerows(sr)
            nspec += len(sr)
        for c in res["cands"]:
            r = rowfmt(day, tm, p, sc, c)
            rows.append(r)
            if c["kind"] != "inversion" and c["stable"] and not c["common"] and a.plots:
                best.append((abs(c["sig"]), p, c, sc["unit"]))
        for c in res["nulls"]:
            nulls.append(rowfmt(day, tm, p, sc, c))
        for i in res["inj"]:
            injr.append(dict(day=day, file=os.path.basename(p), src=i["src"], method=i["method"], f_ghz="%.3f" % i["f"], amp_rel=i["amp"],
                             fwhm_pct=100 * i["w"], snr_channel="%.2f" % i["snr_channel"], found=int(i["found"])))
        if (k + 1) % 20 == 0 or k + 1 == len(files):
            el = time.time() - t0
            print("  %d/%d scans, %d candidates, %.0f s (left ~%.0f s)" % (k + 1, len(files), len(rows), el, el / (k + 1) * (len(files) - k - 1)))
            sys.stdout.flush()
    # day statistics: how many scans of the day show the same feature (any source)
    for r in rows:
        if r["kind"] == "inversion":
            continue
        same = {o["file"] for o in rows if o["day"] == r["day"] and o["method"] == r["method"] and o["pol"] == r["pol"] and o["kind"] == r["kind"]
                and o["common"] == 0 and abs(math.log(float(o["f_ghz"]) / float(r["f_ghz"]))) < max(float(o["fwhm_pct"]), float(r["fwhm_pct"])) / 200.0}
        r["day_scans"] = len(by_day.get(r["day"], ()))
        r["day_scans_same_f"] = len(same)
    with open("candidates.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    if spf is not None:
        spf.close()
    with open("null.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(nulls)
    if injr:
        with open("inject.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, list(injr[0].keys()))
            w.writeheader()
            w.writerows(injr)
    good = [r for r in rows if r["kind"] != "inversion" and r["stable"] == 1 and r["common"] == 0]
    lines = [VERSION, "period %s .. %s, root %s" % (a.d0, a.d1, a.root), "scans read %d, failed %d, days %d" % (nscan, nfail, len(by_day)),
             "threshold %.1f sigma, widths %s" % (a.thr, ", ".join("%g%%" % (100 * w) for w in WIDTHS)),
             "candidates %d (inversions %d); stable and not common %d" % (len(rows), sum(r["kind"] == "inversion" for r in rows), len(good)),
             "  of them seen in >=2 scans of the day: %d" % sum(int(r["day_scans_same_f"] or 0) >= 2 for r in good),
             "  by method: integral %d, peak %d; found by both methods %d" % (
                 sum(r["method"] == "integral" for r in good), sum(r["method"] == "peak" for r in good),
                 sum(r["both"] == 1 for r in good if r["method"] == "integral")),
             "quiet-Sun pseudo-source detections (false alarms): %d, i.e. %.3f per scan" % (len(nulls), len(nulls) / max(nscan, 1))]
    if injr:
        for m in ("integral", "peak"):
            im = [i for i in injr if i["method"] == m]
            if not im:
                continue
            lines.append("injected lines amp=%s fwhm=%s, %s: found %d of %d (completeness %.0f%%)" % (
                inj[0], inj[1], m, sum(i["found"] for i in im), len(im), 100.0 * sum(i["found"] for i in im) / len(im)))
            for lo, hi in ((0, 1), (1, 2), (2, 3), (3, 5), (5, 1e9)):
                sel = [i for i in im if lo <= float(i["snr_channel"]) < hi]
                if sel:
                    lines.append("  line peak / channel noise %s: found %d of %d" % (
                        "%g..%g" % (lo, hi) if hi < 1e9 else ">=%g" % lo, sum(i["found"] for i in sel), len(sel)))
    if a.plots and best:
        os.makedirs("plots", exist_ok=True)
        best.sort(key=lambda b: -b[0])
        done = 0
        for _, p, c, unit in best[:a.plots]:
            if not c.get("spec"):
                continue
            plot(c, dict(path=p, unit=unit), c["spec"], os.path.join("plots", "%s_src%d_%s_%s_%.2fGHz.png" % (
                os.path.basename(p).split(".")[0], c["src"], c["pol"], c["method"], c["f"])))
            done += 1
        lines.append("plots: %d in plots/" % done)
    if spf is not None:
        lines.append("spectra: %d rows (source x channel) in spectra.csv.gz" % nspec)
    lines.append("time %.0f s" % (time.time() - t0))
    with open("summary.txt", "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("written: candidates.csv, null.csv%s%s, summary.txt" % (", inject.csv" if injr else "", "" if a.no_spectra else ", spectra.csv.gz"))
    return 0


def mode_locate(a):
    """look for files of the given days under the given directories (names only; nothing is opened)."""
    be_nice()
    days = [d.strip() for d in a.days.split(",") if d.strip()]
    pats = set()
    for d in days:
        y, m, dd = d.split("-")
        pats.update(["%s%s%s" % (y, m, dd), "%s-%s-%s" % (y, m, dd), "%s%s%s" % (y[2:], m, dd), "%s_%s_%s" % (y, m, dd)])
    rx = re.compile("|".join(re.escape(p) for p in sorted(pats)))
    t0, seen, found = time.time(), 0, []
    for top in a.where:
        if not os.path.isdir(top):
            print("not a directory:", top)
            continue
        base_depth = top.rstrip("/").count("/")
        for dp, dns, fns in os.walk(top):
            if dp.count("/") - base_depth >= a.depth:
                dns[:] = []
            dns[:] = [d for d in dns if not d.startswith(".")]
            for n in dns + fns:
                seen += 1
                if rx.search(n):
                    found.append(os.path.join(dp, n))
            if time.time() - t0 > a.max_seconds:
                print("time limit %d s reached in %s" % (a.max_seconds, dp))
                break
    print("days:", ", ".join(days), "| names looked at:", seen, "| matches:", len(found))
    for p in found[:500]:
        print(p)
    if len(found) > 500:
        print("... and %d more" % (len(found) - 500))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["check", "run", "locate"])
    ap.add_argument("--root", default=DEFAULT_ROOT, help="tree YYYY/MM/*.fits (default %(default)s)")
    ap.add_argument("--day", default=None, help="check: day to look at (default: the latest)")
    ap.add_argument("--from", dest="d0", default=None)
    ap.add_argument("--to", dest="d1", default=None)
    ap.add_argument("--thr", type=float, default=5.0, help="significance threshold, sigma (default 5)")
    ap.add_argument("--min-amp", dest="min_amp", type=float, default=0.03, help="minimum line amplitude, fraction of the I continuum (default 0.03)")
    ap.add_argument("--plots", type=int, default=20, help="plots of the best candidates (0 = none)")
    ap.add_argument("--inject", default=None, help="AMP,FWHM e.g. 0.05,0.10: add one synthetic line per source and count recoveries")
    ap.add_argument("--limit", type=int, default=0, help="first N scans only")
    ap.add_argument("--force", action="store_true", help="start even if the load is high")
    ap.add_argument("--no-spectra", dest="no_spectra", action="store_true", help="do not write spectra.csv.gz")
    ap.add_argument("--where", nargs="+", default=["/data"], help="locate: directories to search")
    ap.add_argument("--days", default="1996-05-10,1996-05-11,1996-05-12", help="locate: comma-separated days")
    ap.add_argument("--depth", type=int, default=6, help="locate: directory depth")
    ap.add_argument("--max-seconds", dest="max_seconds", type=int, default=600, help="locate: time limit")
    a = ap.parse_args()
    if a.mode == "check":
        return mode_check(a)
    if a.mode == "locate":
        return mode_locate(a)
    if not a.d0 or not a.d1:
        ap.error("run needs --from and --to")
    return mode_run(a)


if __name__ == "__main__":
    sys.exit(main())
