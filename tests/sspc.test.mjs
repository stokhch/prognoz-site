// SSPC level1 reading: file names, R/L planes -> I/V, channel order, table without EXTNAME, local source.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readLevel2 } from '../assets/fits.js';
import { parseName, isScan, localSource } from '../assets/archive.js';
import { makeFits } from './fitsbuild.mjs';

test('parseName: level2, SSPC level1, sunview style, gz', () => {
  assert.deepEqual(parseName('20261106_115716_sun0_out.fits'), { day: '2026-11-06', time: '11:57:16', tag: 'sun0', level: 'level2', gz: false });
  assert.equal(parseName('20120922_145812_sun-28.fits').level, 'level1');
  assert.equal(parseName('20120922_145812_sun-28.fits').tag, 'sun-28');
  assert.equal(parseName('2024-01-29_104519_sun+24.fits').day, '2024-01-29');
  assert.equal(parseName('20261106_115716_sun+24.fits.gz').gz, true);
  assert.equal(parseName('index.html'), null);
  assert.equal(parseName('20261106_115716_sun0_out.fits.png'), null);
  assert.ok(isScan('20120926_112850_sun+24.fits', 'sspc'));
  assert.ok(!isScan('20120926_112850_sun+24_out.fits', 'sspc'));
  assert.ok(isScan('20120926_112850_sun+24_out.fits', 'level2'));
  assert.ok(!isScan('20120926_112850_moon+24.fits', 'sspc'));
});

test('SSPC level1: R, L -> I = (R+L)/2, V = (R-L)/2, channels sorted by frequency', () => {
  const R = [[10, 20, 30], [1, 2, 3]], L = [[6, 10, 30], [1, 1, 1]];          // channel 0 = 17 GHz, channel 1 = 3 GHz
  const buf = makeFits({ planes: [[R[0], L[0]], [R[1], L[1]]], freq: [17, 3], tqsun: [12000, 30000], header: { 'DATE-OBS': '2026/11/06', 'TIME-OBS': '08:57:16', CRPIX1: 1, CDELT1: 8, SOLAR_R: 968, AZIMUTH: 24 } });
  const s = readLevel2(buf, { pol: 'RL' });
  assert.deepEqual(s.freq, [3, 17]);
  assert.deepEqual(s.tqsun, [30000, 12000]);
  assert.equal(s.pol, 'RL');
  const I = (c, x) => s.data[(c * 2) * s.nX + x], V = (c, x) => s.data[(c * 2 + 1) * s.nX + x];
  assert.deepEqual([0, 1, 2].map(x => I(1, x)), [8, 15, 30]);
  assert.deepEqual([0, 1, 2].map(x => V(1, x)), [2, 5, 0]);
  assert.deepEqual([0, 1, 2].map(x => I(0, x)), [1, 1.5, 2]);
  assert.equal(I(0, 0) + V(0, 0), 1, 'R = I + V');
  assert.equal(s.obs.date, '2026-11-06');
  assert.equal(s.az, 24);
});

test('level2 stays I, V; Scan_params table found by name', () => {
  const buf = makeFits({ planes: [[[5, 6], [1, 2]]], freq: [3.1], tqsun: [1], extname: 'Scan_params' });
  const s = readLevel2(buf);
  assert.deepEqual(Array.from(s.data), [5, 6, 1, 2]);
  assert.equal(s.pol, 'IV');
});

test('local source: files picked on this computer become a YYYY/MM tree', async () => {
  const f = (name, bytes = new Uint8Array([1, 2])) => ({ name, arrayBuffer: async () => bytes.buffer });
  const src = localSource([f('20261106_115716_sun+24.fits'), f('20261106_120116_sun+22.fits'), f('20251231_090000_sun0_out.fits'), f('notes.txt')]);
  assert.equal(src.skipped, 1);
  assert.deepEqual((await src.list('')).dirs, ['2025/', '2026/']);
  assert.deepEqual((await src.list('2026/')).dirs, ['11/']);
  assert.deepEqual((await src.list('2026/11/')).files, ['20261106_115716_sun+24.fits', '20261106_120116_sun+22.fits']);
  assert.equal((await src.read('2025/12/20251231_090000_sun0_out.fits')).byteLength, 2);
});
