// TP-1, the tape (DESIGN 5.12, docs/spec/P8-tape.md 6): the record as density over time, the moments worth
// finding marked on it, a cue to play, a head to seek. Whether it is open, its zoom and pan are this viewer's;
// the cue and the playback are the engine's. The canvas draws bars, ticks and hatching only; every word is DOM.
import { S, send, esc, $, GLYPH, reduceMotion, hooks } from './state.js';
import { vnow, togglePause } from './clock.js';

const ZOOMS = [['7D', 604800], ['3D', 259200], ['24H', 86400], ['6H', 21600], ['1H', 3600], ['15M', 900]];
const CUE_LEN = [3600, 1800, 900, 300, 120, 60];          // tap-to-cue and landmark span, by zoom
const DURATIONS = [[300, 30], [1800, 60], [3600, 90], [21600, 150], [43200, 180], [86400, 240]];
const FACTOR = { half: 0.5, '1': 1, '2': 2 };
const REAL_MAX = 1800, REQUERY_MS = 20000, SLICE_PX = 2;
const KIND_LEGEND = { window: 'Playing', range: 'Playing', landmark: 'Playing', trace: 'Trace', catchup: 'Catch-up', away: 'Since you left' };

const tape = $('tape'), canvas = $('tpCanvas'), tracksEl = $('tpTracks');
const T = { zoom: 2, view: null, atNow: true, follow: true, data: null, cursor: null, speed: '1', qid: 0, drag: null,
            lastTap: null, lensSig: '', traceSig: '' };

// ---------- time and place ----------
const now = () => Date.now() / 1000;
const span = () => T.view.to - T.view.from;
const width = () => tracksEl.clientWidth || 1;
const xOf = (t) => (t - T.view.from) / span() * width();
const tOf = (x) => T.view.from + x / width() * span();
function playbackDuration(w){
  if (w <= DURATIONS[0][0]) return Math.max(15, DURATIONS[0][1] * w / DURATIONS[0][0]);
  for (let i = 1; i < DURATIONS.length; i++){
    const [w0, d0] = DURATIONS[i - 1], [w1, d1] = DURATIONS[i];
    if (w <= w1) return d0 + (d1 - d0) * (w - w0) / (w1 - w0);
  }
  return 240;
}
const durationFor = (w, speed) => speed === 'real' ? w : playbackDuration(w) / FACTOR[speed];
const pad = (n) => String(n).padStart(2, '0');
function stamp(t, withDay){
  const d = new Date(t * 1000), other = d.toDateString() !== new Date().toDateString();
  const hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
  return (withDay || other) ? `<small>${d.toLocaleDateString(undefined, { weekday: 'short' }).toUpperCase()}</small>${hm}` : hm;
}
const plain = (t) => stamp(t).replace(/<[^>]+>/g, ' ').trim();
function length(s){
  s = Math.round(s);
  if (s < 90) return s + 'S';
  const m = Math.round(s / 60);
  return m < 60 ? m + 'M' : `${Math.floor(m / 60)}H${m % 60 ? pad(m % 60) : ''}`;
}
const cueOut = () => S.cue ? (S.cue.out === 'now' ? now() : S.cue.out) : null;

// ---------- open and close ----------
export function isOpen(){ return !tape.hidden; }
export function setTape(on){
  on = !!on;
  if (on === isOpen()) return;
  S.tapeOpen = on;
  tape.hidden = !on;
  document.body.classList.toggle('taping', on);
  if (on){
    if (!reduceMotion){ tape.classList.remove('growing'); void tape.offsetWidth; tape.classList.add('growing'); }
    if (!T.view) setZoom(T.zoom, null, true);
    if (S.pb) followHead(true);
    query();
    tick();
  }
  hooks.stateChanged();
}

// ---------- the view: zoom and pan ----------
function setZoom(z, around, toNow){
  z = Math.max(0, Math.min(ZOOMS.length - 1, z));
  const w = ZOOMS[z][1];
  T.zoom = z;
  if (toNow || !T.view){ T.view = { from: now() - w, to: now() }; T.atNow = true; }
  else {
    const c = around ?? (T.view.from + T.view.to) / 2, f = (c - T.view.from) / span();
    T.view = { from: c - f * w, to: c - f * w + w };
    clampView();
  }
  query();
}
function clampView(){
  const w = span(), n = now();
  if (T.view.to > n){ T.view = { from: n - w, to: n }; }
  T.atNow = T.view.to >= n - w * 0.01;
}
function pan(frac){
  const d = span() * frac;
  T.view = { from: T.view.from + d, to: T.view.to + d };
  clampView();
  T.follow = false;
  query();
}

// ---------- the data ----------
let queryTimer = 0;
export function query(){
  if (!isOpen() || !T.view) return;
  clearTimeout(queryTimer);
  queryTimer = setTimeout(() => {
    if (T.atNow){ const w = span(); T.view = { from: now() - w, to: now() }; }
    T.qid += 1;
    send({ action: 'tape_query', id: T.qid, from: T.view.from, to: T.view.to,
           slices: Math.max(10, Math.floor(width() / SLICE_PX)), trace: !!S.traceState.field });
  }, 80);
}
setInterval(() => { if (isOpen() && T.atNow) query(); }, REQUERY_MS);
export function receive(msg){
  if (msg.id !== T.qid) return;            // a newer query is on its way
  T.data = msg;
  draw();
  render();
}
// the lens or the trace changed: the tracks change with them
hooks.tapeState = () => {
  const l = S.lensState || {}, lensSig = (l.code || '') + JSON.stringify(l.mute || []), traceSig = String(S.traceState.value || '');
  if (!isOpen()) return;
  if (lensSig !== T.lensSig || traceSig !== T.traceSig){ T.lensSig = lensSig; T.traceSig = traceSig; query(); }
  if (S.pb && T.follow) followHead(false);
  draw();
  render();
};

// ---------- drawing (bars, ticks, hatching: no text on the canvas) ----------
function draw(){
  const d = T.data;
  if (!d || !isOpen()) return;
  const dpr = window.devicePixelRatio || 1, W = width(), H = tracksEl.clientHeight || 1;
  canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  const g = canvas.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const tracks = d.tracks, k = Math.max(1, tracks.length), gap = 3, th = (H - 6 - gap * (k - 1)) / k;
  const sw = Math.max(1, d.slice / span() * W), cIn = S.cue ? S.cue.in : null, cOut = cueOut();
  tracks.forEach((tr, j) => {
    const base = j * (th + gap) + th, max = Math.max(1, ...tr.data.map(c => c[0])), lmax = Math.log2(1 + max);
    g.fillStyle = 'rgba(224,149,31,0.12)'; g.fillRect(16, base, W - 16, 1);                 // baseline
    tr.data.forEach((c, i) => {
      if (!c[0]) return;
      const t = d.from + i * d.slice, x = xOf(t);
      if (x + sw < 16 || x > W) return;
      const h = Math.max(1.5, Math.log2(1 + c[0]) / lmax * (th - 3));
      const inCue = cIn !== null && t >= cIn && t < cOut;
      g.fillStyle = inCue ? '#58b264' : '#3e8a49';                                          // 3:1 on the plate (4.10)
      g.fillRect(x + 0.3, base - h, Math.max(0.8, sw - 0.6), h);
      if (c[2] || c[1]){ g.fillStyle = c[2] ? '#ea5b34' : '#f2a73b'; g.fillRect(x + 0.3, base - h - 2, Math.max(0.8, sw - 0.6), 2); }
    });
  });
  if (d.trace){                                                                            // the traced value's own density
    const max = Math.max(1, ...d.trace), lmax = Math.log2(1 + max);
    g.strokeStyle = '#f4e6c4'; g.lineWidth = 1.5; g.beginPath();
    d.trace.forEach((c, i) => { const x = xOf(d.from + (i + 0.5) * d.slice), y = H - 6 - (c ? Math.log2(1 + c) / lmax * (H - 12) : 0);
      i ? g.lineTo(x, y) : g.moveTo(x, y); });
    g.stroke();
  }
  const hatch = (x0, x1, alpha) => {
    x0 = Math.max(16, x0); x1 = Math.min(W, x1);
    if (x1 <= x0) return;
    g.save(); g.beginPath(); g.rect(x0, 0, x1 - x0, H - 4); g.clip();
    g.fillStyle = '#0a0e0b'; g.fillRect(x0, 0, x1 - x0, H);
    g.strokeStyle = `rgba(149,138,120,${alpha})`; g.lineWidth = 1;
    for (let x = x0 - H; x < x1; x += 6){ g.beginPath(); g.moveTo(x, H); g.lineTo(x + H, 0); g.stroke(); }
    g.restore();
  };
  if (d.oldest !== null && d.oldest > T.view.from) hatch(0, xOf(d.oldest), 0.35);         // before the record: lighter
  d.gaps.forEach(gp => hatch(xOf(gp.from), xOf(gp.to), 0.7));                             // absence never looks like calm
  d.landmarks.filter(m => m.type === 'desk').forEach(m => {                               // cream ticks under the baseline
    g.fillStyle = '#f4e6c4'; g.fillRect(xOf(m.t) - 0.5, H - 4, 1.5, 4); });
}

// ---------- everything in DOM: glyphs, labels, rail, scale, cue, head, box, marks ----------
function render(){
  if (!isOpen()) return;
  const d = T.data, pb = S.pb;
  tape.querySelectorAll('[data-zoom]').forEach(b => b.classList.toggle('on', Number(b.dataset.zoom) === T.zoom));
  const speedNow = pb ? pb.speed : T.speed;
  const rangeLen = pb ? pb.v_end - pb.v_start : S.cue ? cueOut() - S.cue.in : 0;
  tape.querySelectorAll('[data-speed]').forEach(b => {
    b.classList.toggle('on', b.dataset.speed === speedNow);
    b.disabled = b.dataset.speed === 'real' && rangeLen > REAL_MAX;
    if (b.disabled) b.title = '1:1 plays ranges of 30 minutes or less';
  });
  $('tpMode').textContent = pb ? (KIND_LEGEND[pb.kind] || 'Playing') + (pb.paused ? ' held' : '') : 'Explore';
  $('tpPlayKey').textContent = pb ? (pb.paused ? 'Resume' : 'Hold') : 'Play';
  $('tpPlayKey').disabled = !pb && !S.cue;
  if (!d) return;
  $('tpGlyphs').innerHTML = d.tracks.map(t => `<span title="${esc(t.family)}">${t.family === 'other' ? '·' : (GLYPH[t.family] || '○')}</span>`).join('');
  const labels = d.gaps.filter(gp => xOf(gp.to) > 16 && xOf(gp.from) < width())
    .map(gp => `<span style="left:${(xOf(Math.max(gp.from, T.view.from)) + xOf(Math.min(gp.to, T.view.to))) / 2}px">No data ${length(gp.to - gp.from)}</span>`);
  if (d.oldest !== null && d.oldest > T.view.from + span() * 0.08)
    labels.push(`<span style="left:${xOf((T.view.from + d.oldest) / 2)}px">Not recorded</span>`);
  $('tpLabels').innerHTML = labels.join('');
  $('tpRail').innerHTML = d.landmarks.filter(m => m.type !== 'desk' && xOf(m.t) >= 16).map((m, i) =>
    `<button class="notch ${m.type}" style="left:${xOf(m.t)}px" data-mark="${i}" title="${esc(plain(m.t) + ' ' + m.type + ' ' + m.detail)}" aria-label="${esc(m.type + ' at ' + plain(m.t))}"></button>`).join('');
  renderScale();
  renderCue();
  renderBox();
  renderMarks();
}
function renderScale(){
  const w = span(), steps = [[86400, 'day'], [43200], [21600], [10800], [3600], [1800], [600], [300], [120], [60]];
  let step = 86400;
  for (const [s] of steps){ if (w / s <= 8) step = s; else break; }
  if (w / step > 8) step = 86400 * Math.ceil(w / 86400 / 8);
  const off = new Date().getTimezoneOffset() * 60, out = [];
  for (let t = Math.ceil((T.view.from - off) / step) * step + off; t < T.view.to - w * 0.06; t += step){
    const d = new Date(t * 1000);
    const txt = step >= 86400 ? d.toLocaleDateString(undefined, { weekday: 'short' }).toUpperCase() : pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (xOf(t) > 40) out.push(`<span style="left:${xOf(t)}px">${txt}</span>`);
  }
  out.push(`<span style="left:${width() - 18}px">${T.atNow ? 'Now' : plain(T.view.to)}</span>`);
  $('tpScale').innerHTML = out.join('');
}
function renderCue(){
  const cue = $('tpCue'), play = $('tpPlay'), pb = S.pb;
  const c = T.drag && T.drag.cue ? T.drag.cue : S.cue ? { in: S.cue.in, out: cueOut() } : null;
  cue.hidden = !c;
  if (c){ const a = xOf(c.in), b = xOf(c.out); cue.style.left = a + 'px'; cue.style.width = Math.max(2, b - a) + 'px'; }
  play.hidden = !pb;
  if (pb){ const a = xOf(pb.v_start), b = xOf(pb.v_end); play.style.left = a + 'px'; play.style.width = Math.max(2, b - a) + 'px'; }
  let line = '';
  if (c){
    const w = c.out - c.in, sp = pb ? pb.speed : T.speed, dur = durationFor(w, sp === 'real' && w > REAL_MAX ? '1' : sp);
    line = `<b>${plain(c.in)}</b> to <b>${S.cue && S.cue.out === 'now' && !T.drag ? 'now' : plain(c.out)}</b> · ${length(w)} · ${Math.round(w / dur)}X · about ${length(dur)}`;
  } else line = 'Tap the tape to cue a stretch, drag across it to cue exactly, or tap a mark to play it';
  $('tpCueLine').innerHTML = line;
}
function sliceAt(t){
  const d = T.data;
  if (!d) return null;
  const i = Math.floor((t - d.from) / d.slice);
  if (i < 0 || i >= d.slices) return null;
  let n = 0, warn = 0, err = 0, top = null, topN = 0;
  d.tracks.forEach(tr => { const c = tr.data[i]; n += c[0]; warn += c[1]; err += c[2]; if (c[0] > topN){ topN = c[0]; top = tr.family; } });
  return { t: d.from + i * d.slice, n, warn, err, top, topN };
}
function renderBox(){
  const box = $('tpBox'), pb = S.pb, d = T.data;
  if (pb){
    const by = (S.skippedBy || []).map(([s, n]) => `${esc(s)} ${n}`).join(', ');
    box.innerHTML = `<div class="what">Head${pb.paused ? ' · held' : ''}</div><div class="when head" id="tpHeadTime">${stamp(vnow())}</div>
      <div class="row">Not shown <b>+${pb.skipped || 0}</b></div>${by ? `<div class="row">${by}</div>` : ''}
      <div class="row">Speed <b>${pb.speed === 'real' ? '1:1' : pb.speed === 'half' ? '½' : pb.speed}</b></div>`;
    return;
  }
  const s = T.cursor !== null ? sliceAt(T.cursor) : null;
  const muted = d && d.muted ? `<div class="row">Muted <b>${d.muted}</b></div>` : '';
  if (s){
    box.innerHTML = `<div class="what">Cursor</div><div class="when">${stamp(s.t)}</div>
      <div class="row"><b>${s.n}</b> entries</div><div class="row">Warn <b>${s.warn}</b> Err <b>${s.err}</b></div>
      ${s.top ? `<div class="row">Top <b>${esc(s.top)} ${s.topN}</b></div>` : ''}${muted}`;
  } else if (S.cue){
    box.innerHTML = `<div class="what">Cue</div><div class="when">${stamp(S.cue.in)}</div><div class="row">to <b>${S.cue.out === 'now' ? 'now' : plain(S.cue.out)}</b></div>${muted}`;
  } else {
    box.innerHTML = `<div class="what">${esc(ZOOMS[T.zoom][0])} of the record</div><div class="when">${stamp(T.view.from, true)}</div>
      <div class="row">to <b>${T.atNow ? 'now' : plain(T.view.to)}</b></div>${muted}`;
  }
}
function nearestMarks(){
  const d = T.data;
  if (!d) return [];
  const at = S.pb ? vnow() : T.cursor ?? (S.cue ? S.cue.in : T.view.to);
  return [...d.landmarks].sort((a, b) => Math.abs(a.t - at) - Math.abs(b.t - at)).slice(0, 5).sort((a, b) => a.t - b.t);
}
const TYPE_LEGEND = { burst: 'Burst', gap: 'No data', lost: 'Lost', back: 'Back', stale: 'Stale', fresh: 'Fresh', silent: 'Silent',
                      desk: 'Desk', error: 'Error', trace: 'Trace' };
function renderMarks(){
  const marks = nearestMarks();
  $('tpMarks').innerHTML = marks.length ? marks.map(m =>
    `<button class="key mark" data-t="${m.t}"><span class="t">${plain(m.t)}</span><span class="ty ${m.type}">${TYPE_LEGEND[m.type] || m.type}${m.n > 1 ? ' x' + m.n : ''}</span>${esc(String(m.detail).slice(0, 28))}</button>`).join('')
    : '<span class="lg">None in view</span>';
}

// ---------- actions ----------
const playLandmark = (t) => send({ action: 'landmark_play', t, span: CUE_LEN[T.zoom] });
function cueAround(t){
  const half = CUE_LEN[T.zoom] / 2, n = now();
  let a = t - half, b = t + half;
  if (b > n){ a -= b - n; b = n; }
  send({ action: 'cue', in: a, out: b >= n - 1 ? 'now' : b });
}
function playCue(){
  if (!S.cue) return;
  const w = cueOut() - S.cue.in;
  send({ action: 'playback', from: S.cue.in, to: cueOut(), speed: T.speed === 'real' && w > REAL_MAX ? '1' : T.speed });
}
function stepMark(dir){
  const d = T.data;
  if (!d || !d.landmarks.length) return;
  const at = S.pb ? vnow() : T.cursor ?? T.view.to;
  const list = [...d.landmarks].sort((a, b) => a.t - b.t);
  const m = dir > 0 ? list.find(x => x.t > at + 1) : [...list].reverse().find(x => x.t < at - 1);
  if (m) playLandmark(m.t);
}
function setSpeed(sp){
  if (S.pb){ send({ action: 'playback_speed', speed: sp }); return; }
  T.speed = sp;
  render();
}
function setEdge(which){
  const t = S.pb ? vnow() : T.cursor;
  if (t === null || t === undefined) return;
  const n = now();
  let a = S.cue ? S.cue.in : t, b = S.cue ? cueOut() : Math.min(n, t + CUE_LEN[T.zoom]);
  if (which === 'in') a = t; else b = t;
  if (b - a < 10) return;
  send({ action: 'cue', in: a, out: b >= n - 1 ? 'now' : b });
}
function live(){
  if (S.pb) send({ action: 'playback_stop' });
  else setTape(false);
}

tape.addEventListener('click', (e) => {
  e.stopPropagation();                          // the tape is its own instrument: a click here folds nothing else
  const b = e.target.closest('button');
  if (!b || b.disabled) return;
  if (b.dataset.zoom !== undefined) setZoom(Number(b.dataset.zoom), S.pb ? vnow() : T.cursor);
  else if (b.dataset.speed) setSpeed(b.dataset.speed);
  else if (b.dataset.t) playLandmark(Number(b.dataset.t));
  else if (b.dataset.mark !== undefined) playLandmark(T.data.landmarks.filter(m => m.type !== 'desk' && xOf(m.t) >= 16)[Number(b.dataset.mark)].t);
  else if (b.dataset.tp === 'live') live();
  else if (b.dataset.tp === 'play'){ if (S.pb) togglePause(); else playCue(); }
  else if (b.dataset.tp === 'clear') send({ action: 'cue_clear' });
  else if (b.dataset.tp === 'prev') stepMark(-1);
  else if (b.dataset.tp === 'next') stepMark(1);
});

// ---------- gestures on the tracks: point, tap, double-tap, drag a span, drag a handle, drag the head ----------
const localX = (e) => e.clientX - tracksEl.getBoundingClientRect().left;
const snap = (t) => { const d = T.data; return d ? d.from + Math.round((t - d.from) / d.slice) * d.slice : t; };
tracksEl.addEventListener('pointermove', (e) => {
  const x = localX(e), t = tOf(x);
  if (!T.drag){ T.cursor = t; $('tpCursor').hidden = false; $('tpCursor').style.left = x + 'px'; renderBox(); renderMarks(); return; }
  const dr = T.drag;
  dr.moved = dr.moved || Math.abs(e.clientX - dr.x0) > 5;
  if (!dr.moved) return;
  if (dr.what === 'span') dr.cue = { in: Math.min(snap(dr.t0), snap(t)), out: Math.min(now(), Math.max(snap(dr.t0), snap(t))) };
  else if (dr.what === 'in' || dr.what === 'out'){
    const c = dr.cue || { in: S.cue.in, out: cueOut() };
    dr.cue = dr.what === 'in' ? { in: Math.min(t, c.out - 10), out: c.out } : { in: c.in, out: Math.min(now(), Math.max(t, c.in + 10)) };
  } else if (dr.what === 'head'){ dr.seek = Math.max(S.pb.v_start, Math.min(S.pb.v_end, t)); $('tpHead').style.left = xOf(dr.seek) + 'px'; }
  renderCue();
});
tracksEl.addEventListener('pointerleave', () => { if (!T.drag){ T.cursor = null; $('tpCursor').hidden = true; renderBox(); renderMarks(); } });
tracksEl.addEventListener('pointerdown', (e) => {
  e.stopPropagation();
  const handle = e.target.closest('[data-handle]'), head = e.target.closest('#tpHead');
  T.drag = { what: handle ? handle.dataset.handle : head && S.pb ? 'head' : 'span', x0: e.clientX, t0: tOf(localX(e)), moved: false };
  tracksEl.setPointerCapture(e.pointerId);
});
tracksEl.addEventListener('pointerup', (e) => {
  const dr = T.drag;
  T.drag = null;
  if (!dr) return;
  if (dr.moved){
    if (dr.cue && dr.cue.out - dr.cue.in >= 10) send({ action: 'cue', in: dr.cue.in, out: dr.cue.out >= now() - 1 ? 'now' : dr.cue.out });
    if (dr.what === 'head' && dr.seek !== undefined) send({ action: 'playback_seek', v: dr.seek });
    renderCue();
    return;
  }
  const t = dr.t0, pb = S.pb, inside = pb && t >= pb.v_start && t <= pb.v_end;
  const dbl = T.lastTap && performance.now() - T.lastTap.at < 350 && Math.abs(e.clientX - T.lastTap.x) < 24;
  T.lastTap = dbl ? null : { at: performance.now(), x: e.clientX };
  if (inside) send({ action: 'playback_seek', v: t });                          // playing: a tap inside seeks
  else if (dbl){                                                                  // double-tap: cue there and play
    const half = CUE_LEN[T.zoom] / 2, b = Math.min(now(), t + half);
    send({ action: 'playback', from: b - 2 * half, to: b, speed: T.speed === 'real' && 2 * half > REAL_MAX ? '1' : T.speed });
  } else cueAround(t);
});
tracksEl.addEventListener('wheel', (e) => { e.preventDefault(); setZoom(T.zoom + (e.deltaY > 0 ? -1 : 1), tOf(localX(e))); }, { passive: false });
// pan by dragging the scale
const scale = $('tpScale');
scale.addEventListener('pointerdown', (e) => { e.stopPropagation(); T.drag = { what: 'pan', x0: e.clientX, view: { ...T.view } }; scale.setPointerCapture(e.pointerId); });
scale.addEventListener('pointermove', (e) => {
  if (!T.drag || T.drag.what !== 'pan') return;
  const dt = -(e.clientX - T.drag.x0) / width() * span();
  T.view = { from: T.drag.view.from + dt, to: T.drag.view.to + dt };
  clampView(); T.follow = false; draw(); render();
});
scale.addEventListener('pointerup', () => { if (T.drag && T.drag.what === 'pan'){ T.drag = null; query(); } });
tape.addEventListener('pointerdown', (e) => e.stopPropagation());

// ---------- the head: drawn every frame while playing; the view follows it in pages ----------
function followHead(force){
  const pb = S.pb;
  if (!pb || !T.view) return;
  const h = vnow(), w = span();
  if (force || h > T.view.from + 0.9 * w || h < T.view.from){
    T.view = { from: h - 0.1 * w, to: h + 0.9 * w };              // a stepped cut, never a glide
    clampView();
    query();
  }
}
function tick(){
  if (!isOpen()) return;
  const pb = S.pb, head = $('tpHead');
  head.hidden = !pb;
  if (pb && T.view){
    if (T.follow) followHead(false);
    if (!(T.drag && T.drag.what === 'head')) head.style.left = xOf(vnow()) + 'px';
    const ht = $('tpHeadTime');
    if (ht) ht.innerHTML = stamp(vnow());
  }
  requestAnimationFrame(tick);
}
export function playbackChanged(){
  if (!isOpen()) return;
  if (S.pb && T.follow) followHead(false);
  render();
}
export function cueChanged(){ if (isOpen()){ draw(); render(); } }
window.addEventListener('resize', () => { if (isOpen()) query(); });

// ---------- keys while the tape is open (Y opens it from anywhere) ----------
window.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input, textarea')) return;
  const k = e.key;
  if (k === 'y' || k === 'Y'){ setTape(!isOpen()); e.stopPropagation(); return; }
  if (!isOpen() || S.openDetailId !== null) return;
  const act = {
    ' ': () => { if (!S.pb && S.cue) playCue(); else togglePause(); },
    '[': () => setEdge('in'), ']': () => setEdge('out'),
    ',': () => stepMark(-1), '.': () => stepMark(1),
    '+': () => setZoom(T.zoom + 1, T.cursor ?? (S.pb ? vnow() : null)), '=': () => setZoom(T.zoom + 1, T.cursor ?? (S.pb ? vnow() : null)),
    '-': () => setZoom(T.zoom - 1, T.cursor ?? (S.pb ? vnow() : null)),
    'ArrowLeft': () => pan(-0.1), 'ArrowRight': () => pan(0.1),
    'f': () => { T.follow = true; followHead(true); }, 'F': () => { T.follow = true; followHead(true); },
    '1': () => setSpeed('half'), '2': () => setSpeed('1'), '3': () => setSpeed('2'), '4': () => setSpeed('real'),
    'l': live, 'L': live,
    'Escape': () => { if (T.drag){ T.drag = null; renderCue(); } else if (!S.moduleOpen) setTape(false); else return false; },
  }[k];
  if (!act) return;
  if (act() === false) return;
  e.preventDefault();
  e.stopPropagation();                         // the tape owns these keys while it is open (capture phase)
}, true);
