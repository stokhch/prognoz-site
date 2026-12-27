"""Tests of find_lines.py on the real level2 scan of the site copy and on SSPC-like level1 scans made from it.

    python3 -m unittest discover -s tools/lines -v
"""
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import find_lines as F  # noqa: E402
import make_test_scans as M  # noqa: E402


def run(root, out):
    subprocess.check_call([sys.executable, os.path.join(HERE, "find_lines.py"), "run", "--root", root, "--from", "2026-11-06",
                           "--to", "2026-11-06", "--plots", "0", "--force"], cwd=out, stdout=subprocess.DEVNULL)
    with open(os.path.join(out, "candidates.csv")) as fh:
        rows = list(csv.DictReader(fh))
    return [r for r in rows if r["stable"] == "1" and r["common"] == "0" and r["kind"] != "inversion"]


class Names(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(F.parse_name("20261106_115716_sun0_out.fits")["day"], "2026-11-06")
        self.assertEqual(F.parse_name("2024-01-29_104519_sun+24.fits")["tag"], "sun+24")
        self.assertEqual(F.parse_name("20120922_145812_sun-28.fits.gz")["time"], "14:58:12")
        self.assertIsNone(F.parse_name("notes.txt"))


class Reader(unittest.TestCase):
    def test_level1_planes(self):
        tmp = tempfile.mkdtemp()
        try:
            p = M.make(tmp, 7.0, 0.1, 0.0, -581)[0]
            l1, l2 = F.read_scan(p), F.read_scan(M.SRC)
            self.assertEqual(l1["level"], "level1")
            self.assertTrue((l1["freq"][1:] >= l1["freq"][:-1]).all(), "channels sorted by frequency")
            # R, L -> I = (R+L)/2, V = (R-L)/2 gives back the level2 planes (+ the added noise in I)
            self.assertLess(abs(float((l1["V"] - l2["V"]).std())), 1e-3 * float(abs(l2["I"]).mean()))
        finally:
            shutil.rmtree(tmp)


class Search(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_injected_line_is_found(self):
        root, out = os.path.join(self.tmp, "line"), os.path.join(self.tmp, "out1")
        os.makedirs(out)
        M.make(root, 7.0, 0.10, 0.15, -581)
        good = run(root, out)
        hit = [r for r in good if r["pol"] == "I" and r["kind"] == "emission" and 6.6 < float(r["f_ghz"]) < 7.5
               and abs(float(r["x_arcsec"]) + 581) < 30]
        self.assertGreaterEqual(len(hit), 2, "the line is found on at least 2 of the 3 azimuths")
        import gzip
        with gzip.open(os.path.join(out, "spectra.csv.gz"), "rt") as fh:
            sp = list(csv.DictReader(fh))
        self.assertEqual(len({(r["file"], r["src"]) for r in sp}) * 77, len(sp), "one row per source and channel")
        line = [float(r["I"]) for r in sp if r["src"] == "2" and r["file"].endswith("sun+0.fits") and r["I"]]
        self.assertGreaterEqual(len(line), 70, "fluxes in all good channels (bad ones are left empty)")

    def test_clean_scan_has_few_candidates(self):
        root, out = os.path.join(self.tmp, "clean"), os.path.join(self.tmp, "out2")
        os.makedirs(out)
        M.make(root, 7.0, 0.10, 0.0, -581)
        good = run(root, out)
        # the "clean" scans are copies of a real scan, which has its own features: limits per method
        integral = [r for r in good if r["method"] == "integral"]
        peak = [r for r in good if r["method"] == "peak"]
        both = [r for r in integral if r["both"] == "1"]
        self.assertLessEqual(len(integral), 3, "integral method, 3 scans without injected lines: %s" % integral)
        self.assertLessEqual(len(both), 3, "found by both methods: %s" % both)
        self.assertLessEqual(len(peak), 6, "peak method (more sensitive, noisier): %s" % peak)
        with open(os.path.join(out, "null.csv")) as fh:
            nulls = list(csv.DictReader(fh))
        self.assertLessEqual(sum(r["method"] == "integral" for r in nulls), 3, "quiet-Sun pseudo-sources, integral")
        self.assertLessEqual(len(nulls), 8, "quiet-Sun pseudo-sources, both methods")


if __name__ == "__main__":
    unittest.main()
