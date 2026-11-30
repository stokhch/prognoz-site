// Build small FITS files in memory for tests: primary (n_chan, 2, n_x) float32 cube and a binary table with
// FREQ and TQSUN (float32), as RATAN level2 (EXTNAME 'Scan_params') or SSPC level1 (no EXTNAME).
const card = (k, v) => {
  const val = typeof v === 'string' ? `'${v.padEnd(8)}'` : typeof v === 'boolean' ? (v ? 'T' : 'F') : String(v);
  return (k.padEnd(8) + (k === 'END' ? '' : '= ' + val.padStart(typeof v === 'string' ? 0 : 20))).padEnd(80);
};
const block = cards => { const s = [...cards, 'END'.padEnd(80)].join(''); return s.padEnd(Math.ceil(s.length / 2880) * 2880); };

export function makeFits({ planes, freq, tqsun, header = {}, extname = null }) {
  const nChan = planes.length, nX = planes[0][0].length;
  const h0 = block([card('SIMPLE', true), card('BITPIX', -32), card('NAXIS', 3), card('NAXIS1', nX), card('NAXIS2', 2), card('NAXIS3', nChan),
    ...Object.entries(header).map(([k, v]) => card(k, v))]);
  const data = new DataView(new ArrayBuffer(Math.ceil(nChan * 2 * nX * 4 / 2880) * 2880));
  let i = 0;
  for (const ch of planes) for (const pl of ch) for (const v of pl) data.setFloat32(4 * i++, v);
  const cards = [card('XTENSION', 'BINTABLE'), card('BITPIX', 8), card('NAXIS', 2), card('NAXIS1', 8), card('NAXIS2', nChan), card('PCOUNT', 0), card('GCOUNT', 1), card('TFIELDS', 2),
    card('TTYPE1', 'FREQ'), card('TFORM1', '1E'), card('TTYPE2', 'TQSUN'), card('TFORM2', '1E')];
  if (extname) cards.push(card('EXTNAME', extname));
  const h1 = block(cards);
  const tab = new DataView(new ArrayBuffer(Math.ceil(nChan * 8 / 2880) * 2880));
  freq.forEach((f, r) => { tab.setFloat32(r * 8, f); tab.setFloat32(r * 8 + 4, tqsun[r]); });
  const enc = new TextEncoder(), parts = [enc.encode(h0), new Uint8Array(data.buffer), enc.encode(h1), new Uint8Array(tab.buffer)];
  const out = new Uint8Array(parts.reduce((a, p) => a + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out.buffer;
}
