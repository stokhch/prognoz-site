// Archive sources for the data page. Three kinds, one interface:
//   http  — an Apache autoindex tree read over HTTP, the way sunview does it (remote_catalog.py): collect
//           <a href>, drop the parent, sort links, other levels and other hosts; a name ending with '/' is a
//           directory. Listings are cached in sessionStorage for a few minutes.
//   local — files on this computer (a folder or several files picked in the browser); nothing is uploaded,
//           the tree is built from the file names (YYYY/MM/<file>).
// Formats: 'level2' — prognoz level2 scans *_out.fits (planes I, V); 'sspc' — SSPC level1 *sun*.fits from
// solar.sao.ru (planes R, L, as IDL rat_read.pro and sunview reader_fits._read_sspc_format).
//
// source: {id, name, kind, format, url?, list(rel) -> {dirs, files}, href(rel), read(rel) -> ArrayBuffer}

const TTL_MS = 5 * 60 * 1000;

export function normalizeHref(href, baseUrl, currentUrl) {
  const clean = href.split('?')[0].split('#')[0].trim();
  if (!clean || clean === './' || clean === '../' || clean === '/') return null;
  let absolute;
  try { absolute = new URL(clean, currentUrl).href; } catch (e) { return null; }
  if (!absolute.startsWith(baseUrl)) return null;
  if (!absolute.startsWith(currentUrl)) return null;
  const rel = absolute.slice(currentUrl.length);
  if (!rel || rel.replace(/\/$/, '').includes('/')) return null;
  return decodeURIComponent(rel);
}

// one directory level of an autoindex page; a failed request of another site is most often CORS
export async function listLevel(baseUrl, url) {
  const key = 'ls:' + url;
  try {
    const c = JSON.parse(sessionStorage.getItem(key) || 'null');
    if (c && Date.now() - c.t < TTL_MS) return c.v;
  } catch (e) { /* storage may be unavailable */ }
  let r;
  try { r = await fetch(url, { cache: 'no-cache', signal: AbortSignal.timeout(10000) }); }
  catch (e) { throw new Error(netHint(url, e)); }
  if (!r.ok) throw new Error(url + ': HTTP ' + r.status);
  const doc = new DOMParser().parseFromString(await r.text(), 'text/html');
  const dirs = new Set(), files = new Set();
  for (const a of doc.querySelectorAll('a[href]')) {
    const rel = normalizeHref(a.getAttribute('href'), baseUrl, url);
    if (rel === null) continue;
    (rel.endsWith('/') ? dirs : files).add(rel);
  }
  const v = { dirs: [...dirs].sort(), files: [...files].sort() };
  try { sessionStorage.setItem(key, JSON.stringify({ t: Date.now(), v })); } catch (e) { /* ignore */ }
  return v;
}

function netHint(url, e) {
  if (e && e.name === 'TimeoutError') return url + ': no answer in 10 s';
  let other = false;
  try { other = new URL(url).origin !== location.origin; } catch (x) { /* relative */ }
  if (other && location.protocol === 'https:' && url.startsWith('http:')) return url + ': blocked — an http address cannot be read from an https page';
  return url + (other ? ': the server does not allow reading from this site (CORS header Access-Control-Allow-Origin is missing) or is unreachable' : ': ' + (e.message || e));
}

// Scan file names:
//   20261106_115716_sun0_out.fits      level2 (prognoz), local time in the name
//   20261106_115716_sun+24.fits        SSPC level1
//   2026-11-06_115716_sun+24.fits      SSPC level1, sunview style
// (optionally .gz) -> {day, time, tag, level}
export function parseName(name) {
  const m = String(name).match(/^(\d{4})-?(\d{2})-?(\d{2})_(\d{2})(\d{2})(\d{2})_([A-Za-z]+[+-]?\d+(?:\.\d+)?|[A-Za-z]+)(_out)?\.fits(\.gz)?$/i);
  if (!m) return null;
  return { day: `${m[1]}-${m[2]}-${m[3]}`, time: `${m[4]}:${m[5]}:${m[6]}`, tag: m[7], level: m[8] ? 'level2' : 'level1', gz: !!m[9] };
}

// which files of a listing belong to a source format
export function isScan(name, format) {
  const p = parseName(name);
  if (!p) return false;
  return format === 'sspc' ? p.level === 'level1' && /^sun/i.test(p.tag) : p.level === 'level2';
}

async function fetchBytes(url) {
  let r;
  try { r = await fetch(url, { signal: AbortSignal.timeout(90000) }); }
  catch (e) { throw new Error(netHint(url, e)); }
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.arrayBuffer();
}

// gzip-compressed FITS (*.fits.gz) are unpacked in the browser
export async function gunzipIfNeeded(buf) {
  const b = new Uint8Array(buf, 0, Math.min(2, buf.byteLength));
  if (b[0] !== 0x1f || b[1] !== 0x8b) return buf;
  if (typeof DecompressionStream === 'undefined') throw new Error('this browser cannot unpack .gz');
  const s = new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Response(s).arrayBuffer();
}

// an http address cannot be read from an https page (mixed content), whatever the server allows
export const blockedByHttps = url => location.protocol === 'https:' && /^http:/i.test(url);

export function httpSource({ id, name, url, format }) {
  let base = url.endsWith('/') ? url : url + '/';
  // the same server as the page: read by path, so http/https of the page does not matter
  try { const u = new URL(base, location.href); if (u.host === location.host) base = location.origin + u.pathname; } catch (e) { /* keep */ }
  const src = {
    id, name, kind: 'http', format, url: base, blocked: blockedByHttps(base) ? 'https' : null,
    list: rel => listLevel(src.url, src.url + rel),
    href: rel => src.url + rel,
    read: async rel => gunzipIfNeeded(await fetchBytes(src.url + rel)),
  };
  return src;
}

// files picked on this computer -> a YYYY/MM/<name> tree; files with other names are skipped
export function localSource(fileList) {
  const files = new Map();
  let skipped = 0;
  for (const f of fileList) {
    const p = parseName(f.name);
    if (!p) { skipped++; continue; }
    files.set(p.day.slice(0, 4) + '/' + p.day.slice(5, 7) + '/' + f.name, f);
  }
  const level1 = [...files.keys()].filter(k => parseName(k.split('/').pop()).level === 'level1').length;
  const src = {
    id: 'disk', name: 'this computer (' + files.size + ' file' + (files.size === 1 ? '' : 's') + ')', kind: 'local',
    format: 'any', skipped, level1, files,
    list: async rel => {
      const depth = rel.split('/').filter(Boolean).length, dirs = new Set(), out = [];
      for (const k of files.keys()) {
        if (!k.startsWith(rel)) continue;
        const rest = k.slice(rel.length).split('/');
        if (rest.length > 1) dirs.add(rest[0] + '/'); else if (depth === 2) out.push(rest[0]);
      }
      return { dirs: [...dirs].sort(), files: out.sort() };
    },
    href: rel => (files.has(rel) ? URL.createObjectURL(files.get(rel)) : '#'),
    read: async rel => {
      const f = files.get(rel);
      if (!f) throw new Error('file not found: ' + rel);
      return gunzipIfNeeded(await f.arrayBuffer());
    },
  };
  return src;
}

// Sources offered on the data page, in this order: the copy shipped with the site, data/config.json
// "archives" (level2 *_out.fits, e.g. spbf.sao.ru/data/level2/; {id, name, url}) and "sspc" (SSPC level1 on
// solar.sao.ru, read like sunview). A remote archive needs Apache autoindex and, for another site, https
// and CORS; on the same server as the page neither is needed.
export const SSPC_DEFAULT = 'https://solar.sao.ru/data/sspc/';   // steps down into sun/ and level1/ itself

export async function sources() {
  let cfg = {};
  try { const r = await fetch('data/config.json', { cache: 'no-cache' }); if (r.ok) cfg = await r.json(); } catch (e) { /* no config */ }
  const out = [httpSource({ id: 'copy', name: 'site copy (real scan 06.11.2026)', url: new URL('data/ratan/', location.href).href, format: 'level2' })];
  (cfg.archives || []).forEach((a, i) => { if (a && a.url) out.push(httpSource({ id: a.id || 'arc' + i, name: a.name || a.url, url: a.url, format: 'level2' })); });
  const s = cfg.sspc === undefined ? { name: 'solar.sao.ru — SSPC level1', url: SSPC_DEFAULT } : cfg.sspc;
  if (s && s.url) out.push(httpSource({ id: 'sspc', name: s.name || s.url, url: s.url, format: 'sspc' }));
  return out;
}

// default source: an archive on the same server as the page (the site opened from spbf.sao.ru), else the copy
export function defaultSourceId(list) {
  const same = list.find(x => x.id !== 'copy' && x.url && x.url.startsWith(location.origin + '/'));
  return same ? same.id : 'copy';
}

// Open a source: read the top level; if it has no year directories but one "level1/" (or "sun/") step
// on the way, go down to it, so both .../sspc/sun/ and .../sspc/sun/level1/ work.
export async function openSource(src) {
  let top = await src.list('');
  for (let i = 0; i < 2 && src.kind === 'http' && !top.dirs.some(d => /^\d{4}\/$/.test(d)); i++) {
    const step = top.dirs.find(d => /^(level1|sun)\/$/i.test(d));
    if (!step) break;
    src.url += step;
    top = await src.list('');
  }
  return { ...src, top };
}
