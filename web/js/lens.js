// The LENS bank: lens keys, the HIDDEN readout and the channel strips (DESIGN 5.11). Built from engine state only
// (lens, prefs.lenses, meters); tapping sends set_lens, set_floor, set_mute, solo.
import { S, send, esc, $, FAMILIES, GLYPH } from './state.js';

const FLOORS = ['err', 'warn', 'all'];
const ANGLE = { err: -60, warn: 0, all: 60 };
const unfolded = new Set();                       // families folded out on this screen (view state, not engine state)

export function nextLens(){
  const ls = (S.prefsState && S.prefsState.lenses) || [];
  if (!ls.length) return;
  const i = ls.findIndex(l => S.lensState && l.code === S.lensState.code);
  send({action:'set_lens', code: ls[(i + 1) % ls.length].code});
}

function floorOf(lens, key, family){
  const f = lens.floors || {};
  return f[key] || (family ? f['family:' + family] : null) || f['*'] || 'all';
}
const mutedOf = (lens, key, family) => (lens.mute || []).includes(key) || (!!family && (lens.mute || []).includes('family:' + family));

function meter(rate){                              // 8 segments, log scale over entries per minute, top two amber
  const n = Math.min(8, Math.ceil(Math.log2(rate + 1)));
  return Array.from({length: 8}, (_, i) => `<i class="${i < n ? 'lit' : ''}${i >= 6 ? ' peak' : ''}"></i>`).join('');
}

function strip(lens, key, label, rate, family, isFam){
  const floor = floorOf(lens, key, isFam ? null : family);
  const muted = mutedOf(lens, key, isFam ? null : family);
  const solo = (lens.solo || []).includes(key);
  const own = !isFam && ((lens.floors || {})[key] || (lens.mute || []).includes(key));
  const name = isFam ? `<span class="g">${GLYPH[family] || '○'}</span>${esc(label)}` : esc(label);
  return `<div class="strip ${isFam ? 'fam' : 'src'}${muted ? ' muted' : ''}${isFam && unfolded.has(family) ? ' unf' : ''}" data-key="${esc(key)}">
    ${own ? '<span class="ovr" title="override"></span>' : ''}
    <button class="name" ${isFam ? `data-fold="${esc(family)}"` : ''} title="${esc(label)}">${name}</button>
    <div class="meter">${meter(rate)}</div>
    <button class="dial" data-floor="${floor}" style="--a:${ANGLE[floor]}deg" aria-label="floor ${floor}"></button>
    <span class="det">${floor.toUpperCase()}</span>
    <div class="ms"><button class="key mini${muted ? ' on' : ''}" data-mute aria-label="mute">M</button><button class="key mini${solo ? ' on' : ''}" data-solo aria-label="solo">S</button></div>
  </div>`;
}

export function renderLens(){
  const lens = S.lensState, ls = (S.prefsState && S.prefsState.lenses) || [];
  if (!lens) return;
  $('lensKeys').innerHTML = ls.map(l => `<button class="key${l.code === lens.code ? ' on' : ''}" data-lens="${esc(l.code)}"><span class="code">${esc(l.code)}</span>${esc(l.name)}</button>`).join('')
    + `<span class="readout">Hidden <b>${String(lens.hidden || 0).padStart(2, '0')}</b></span>`;
  const bySrc = {}, byFam = {};
  for (const m of S.meters){ (bySrc[m.family] = bySrc[m.family] || []).push(m); byFam[m.family] = (byFam[m.family] || 0) + m.rate; }
  const html = [];
  for (const f of FAMILIES){
    if (!(f in byFam)) continue;
    html.push(strip(lens, 'family:' + f, f, byFam[f], f, true));
    if (unfolded.has(f)) for (const m of bySrc[f]) html.push(strip(lens, 'source:' + m.source, m.source, m.rate, f, false));
  }
  $('lensStrips').innerHTML = html.join('');
}

$('lensKeys').addEventListener('click', (e) => {
  const k = e.target.closest('[data-lens]');
  if (k) send({action:'set_lens', code: k.dataset.lens});
});
$('lensStrips').addEventListener('click', (e) => {
  const s = e.target.closest('.strip');
  if (!s || !S.lensState) return;
  const key = s.dataset.key, lens = S.lensState;
  const fold = e.target.closest('[data-fold]');
  if (fold){ const f = fold.dataset.fold; unfolded.has(f) ? unfolded.delete(f) : unfolded.add(f); renderLens(); return; }
  const dial = e.target.closest('[data-floor]');
  if (dial){ send({action:'set_floor', key, floor: FLOORS[(FLOORS.indexOf(dial.dataset.floor) + 1) % 3]}); return; }
  if (e.target.closest('[data-mute]')){ send({action:'set_mute', key, on: !(lens.mute || []).includes(key)}); return; }
  if (e.target.closest('[data-solo]')) send({action:'solo', key, on: !(lens.solo || []).includes(key)});
});
