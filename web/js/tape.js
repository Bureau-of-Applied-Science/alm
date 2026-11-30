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
const T = { zoom: 2, custom: false, view: null, atNow: true, follow: true, data: null, cursor: null, speed: '1', qid: 0,
            drag: null, dropped: null, marks: [], traceMarks: [], mid: 0, traceDirty: false, linkSig: '',
            oldest: null, picked: null, hot: null, reelAt: 0, swiped: false, swipedFree: false, put: null, passed: '', sought: null, lastTap: null, lensSig: '', traceSig: '', over: null, oqid: 0 };
const WEEK = 7 * 86400, OVER_PX = 3;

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
// what was just let go stays where it was put until the engine echoes it; if no answer comes, the engine's state wins
const HOLD_MS = 1500;
const held = (h) => h && performance.now() - h.at < HOLD_MS ? h : null;
function shownCue(){
  if (T.drag && T.drag.cue) return T.drag.cue;
  return held(T.dropped) || (S.cue ? { in: S.cue.in, out: cueOut() } : null);
}

// ---------- open and close ----------
let closing = 0;                              // the timer of a goodbye in progress: closed, but still on the glass
export function isOpen(){ return !tape.hidden && !closing; }
function gone(){                              // the strip goes back to the lanes
  clearTimeout(closing);
  closing = 0;
  tape.classList.remove('glitch');
  tape.hidden = true;
  document.body.classList.remove('taping');
}
export function setTape(on){
  on = !!on;
  if (on === isOpen()) return;
  S.tapeOpen = on;
  if (on){
    clearTimeout(closing);                    // reopened mid-glitch
    closing = 0;
    tape.classList.remove('glitch');
    tape.hidden = false;
    document.body.classList.add('taping');
    if (!reduceMotion){ tape.classList.remove('growing'); void tape.offsetWidth; tape.classList.add('growing'); }
    if (!T.view) setZoom(T.zoom, null, true);
    if (S.pb) followHead(true);
    T.traceDirty = true;
    T.swipedFree = false;
    query();
    queryOverview();
    queryMarks();
    tick();
  } else if (reduceMotion) gone();
  else {                                      // the clock's goodbye (clock.css): break up, collapse, gone
    tape.classList.remove('growing');
    tape.classList.add('glitch');
    closing = setTimeout(gone, 540);
  }
  hooks.stateChanged();
}

// ---------- the view: zoom and pan ----------
function setZoom(z, around, toNow){
  z = Math.max(0, Math.min(ZOOMS.length - 1, z));
  const w = ZOOMS[z][1];
  T.zoom = z;
  T.custom = false;
  // at the live edge, zooming keeps now in view; elsewhere it zooms around the pointer (or the middle)
  if (toNow || !T.view || (T.atNow && (around === null || around === undefined))){ T.view = { from: now() - w, to: now() }; T.atNow = true; }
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
  placeReel();                                 // the reel needs no query: it moves in the same event as the view
  clearTimeout(queryTimer);
  queryTimer = setTimeout(() => {
    if (T.atNow){ const w = span(); T.view = { from: now() - w, to: now() }; }
    T.qid += 1;
    send({ action: 'tape_query', id: T.qid, from: T.view.from, to: T.view.to,
           slices: Math.max(10, Math.floor(width() / SLICE_PX)), trace: !!S.traceState.field });
  }, 80);
}
setInterval(() => { if (isOpen() && T.atNow) query(); if (isOpen()) queryMarks(); }, REQUERY_MS);
setInterval(() => { if (isOpen()) queryOverview(); }, 60000);
// the whole record (up to the week the screen keeps), for the strip with the draggable frame
const overEl = $('tpOver'), overCanvas = $('tpOverCanvas'), frame = $('tpFrame');
function overRange(){
  const n = now(), o = T.over && T.over.oldest ? Math.max(T.over.oldest, n - WEEK) : n - WEEK;
  return { from: Math.min(o, T.view ? T.view.from : o), to: n };
}
function queryOverview(){
  if (!isOpen()) return;
  const r = overRange();
  T.oqid -= 1;                                // overview ids are negative, the tape's positive
  send({ action: 'tape_query', id: T.oqid, from: r.from, to: r.to, slices: Math.max(20, Math.floor((overEl.clientWidth || 600) / OVER_PX)) });
}
// every mark in the record, whatever the view shows (docs/spec/P8d-marks.md 4.1)
function queryMarks(){
  if (!isOpen()) return;
  T.mid += 1;                                   // the traced value is read from every row: asked for only when it changed
  send({ action: 'tape_marks', id: T.mid, trace: !!S.traceState.field && T.traceDirty });
}
export function receiveMarks(msg){
  if (msg.id !== T.mid) return;
  T.marks = msg.marks;
  T.oldest = msg.oldest;
  if (msg.trace_marks !== null){ T.traceMarks = msg.trace_marks; T.traceDirty = false; }
  draw();
  render();
}
const allMarks = () => (S.traceState.field ? T.marks.concat(T.traceMarks) : [...T.marks]).sort((a, b) => a.t - b.t);
const reelMarks = () => allMarks().filter(m => m.type !== 'desk');
export function receive(msg){
  if (msg.id < 0){
    if (msg.id !== T.oqid) return;
    T.over = msg;
    // the first answer says where the record starts: ask again for just that stretch, so a short record fills the strip
    if (msg.oldest !== null && msg.oldest > msg.from + 2 * msg.slice && !T.overNarrowed){ T.overNarrowed = true; queryOverview(); }
    drawOverview();
    return;
  }
  if (msg.id !== T.qid) return;            // a newer query is on its way
  T.data = msg;
  draw();
  render();
}
const ovRange = () => T.over ? { from: T.over.from, to: T.over.to } : overRange();
const ovX = (t) => { const r = ovRange(); return (t - r.from) / (r.to - r.from) * (overEl.clientWidth || 1); };
const ovT = (x) => { const r = ovRange(); return r.from + x / (overEl.clientWidth || 1) * (r.to - r.from); };
function drawOverview(){
  const o = T.over;
  if (o && isOpen()){
    const dpr = window.devicePixelRatio || 1, W = overEl.clientWidth || 1, H = overEl.clientHeight || 1;
    overCanvas.width = Math.round(W * dpr); overCanvas.height = Math.round(H * dpr);
    const g = overCanvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const sums = Array.from({ length: o.slices }, (_, i) => o.tracks.reduce((a, tr) => a + tr.data[i][0], 0));
    const errs = Array.from({ length: o.slices }, (_, i) => o.tracks.reduce((a, tr) => a + tr.data[i][2], 0));
    const lmax = Math.log2(1 + Math.max(1, ...sums)), sw = Math.max(1, o.slice / (o.to - o.from) * W);
    sums.forEach((n, i) => {
      if (!n) return;
      const x = ovX(o.from + i * o.slice), h = Math.max(1, Math.log2(1 + n) / lmax * (H - 4));
      g.fillStyle = '#3e8a49'; g.fillRect(x, H - h, Math.max(0.8, sw - 0.4), h);
      if (errs[i]){ g.fillStyle = '#ea5b34'; g.fillRect(x, H - h - 2, Math.max(0.8, sw - 0.4), 2); }
    });
    o.gaps.forEach(gp => { g.fillStyle = 'rgba(149,138,120,0.55)'; g.fillRect(ovX(gp.from), 0, Math.max(1, ovX(gp.to) - ovX(gp.from)), H); });
    if (o.oldest !== null && o.oldest > o.from){ g.fillStyle = 'rgba(149,138,120,0.3)'; g.fillRect(0, 0, ovX(o.oldest), H); }
  }
  placeFrame();
}
function placeFrame(){
  if (!T.view) return;
  const a = Math.max(0, ovX(T.view.from)), b = Math.min(overEl.clientWidth || 1, ovX(T.view.to));
  frame.style.left = a + 'px'; frame.style.width = Math.max(8, b - a) + 'px';
}
// drag the frame to move the view, drag an edge to resize it (a span between the zoom steps)
frame.addEventListener('pointerdown', (e) => {
  e.stopPropagation();
  const edge = e.target.closest('[data-edge]');
  T.drag = { what: edge ? 'edge-' + edge.dataset.edge : 'frame', x0: e.clientX, view: { ...T.view } };
  frame.setPointerCapture(e.pointerId);
});
frame.addEventListener('pointermove', (e) => {
  const dr = T.drag;
  if (!dr || !dr.what.startsWith('frame') && !dr.what.startsWith('edge')) return;
  const dt = ovT(e.clientX - dr.x0) - ovT(0), n = now(), min = 600;
  let { from, to } = dr.view;
  const lo = Math.min(ovRange().from, from);                       // the strip's left end: the frame never leaves it
  if (dr.what === 'frame'){ const d = Math.max(lo - from, Math.min(n - to, dt)); from += d; to += d; }
  else if (dr.what === 'edge-l') from = Math.max(lo, Math.min(from + dt, to - min));
  else to = Math.min(n, Math.max(to + dt, from + min));
  T.atNow = to >= n - (to - from) * 0.01;
  if (T.atNow){ if (dr.what === 'frame') from += n - to; to = n; }  // snap to now while held, not after the release
  T.view = { from, to };
  if (dr.what !== 'frame'){                                         // a free span: the nearest zoom step sets the cue length
    T.custom = true;
    const w = to - from;
    T.zoom = ZOOMS.reduce((best, z, i) => Math.abs(Math.log(z[1] / w)) < Math.abs(Math.log(ZOOMS[best][1] / w)) ? i : best, 0);
  }
  T.follow = false;
  placeFrame(); draw(); render();
});
frame.addEventListener('pointerup', () => { if (T.drag){ T.drag = null; query(); } });
// tap the strip outside the frame: centre the view there
overEl.addEventListener('pointerdown', (e) => {
  if (e.target !== overEl && e.target !== overCanvas) return;
  e.stopPropagation();
  const t = ovT(e.clientX - overEl.getBoundingClientRect().left), w = span(), n = now();
  T.view = { from: Math.min(t - w / 2, n - w), to: Math.min(t + w / 2, n) };
  clampView(); T.follow = false; placeFrame(); query();
});
// the lens or the trace changed: the tracks change with them
hooks.tapeState = () => {
  const l = S.lensState || {}, lensSig = (l.code || '') + JSON.stringify(l.mute || []), traceSig = String(S.traceState.value || '');
  if (!isOpen()) return;
  const linkSig = JSON.stringify(Object.entries(S.links).map(([name, l]) => [name, l.state]));
  if (lensSig !== T.lensSig || traceSig !== T.traceSig){
    if (traceSig !== T.traceSig) T.traceMarks = [];
    T.lensSig = lensSig; T.traceSig = traceSig; T.linkSig = linkSig; T.traceDirty = true;
    query(); queryMarks();
  } else if (linkSig !== T.linkSig){ T.linkSig = linkSig; query(); queryMarks(); }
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
  T.marks.filter(m => m.type === 'desk' && xOf(m.t) >= 16).forEach(m => {                               // cream ticks under the baseline
    g.fillStyle = '#f4e6c4'; g.fillRect(xOf(m.t) - 0.5, H - 4, 1.5, 4); });
}

// Buttons updated in place by their mark's key, never rebuilt, so a press is not lost to a refresh.
function keyed(box, items, dress){
  const old = new Map([...box.querySelectorAll(':scope > [data-key]')].map(el => [el.dataset.key, el]));
  box.querySelectorAll(':scope > :not([data-key])').forEach(el => el.remove());
  items.forEach((item, i) => {
    let el = old.get(item.key);
    old.delete(item.key);
    if (!el){ el = document.createElement('button'); el.dataset.key = item.key; }
    dress(el, item);
    if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null);
  });
  old.forEach(el => el.remove());
}

// ---------- everything in DOM: glyphs, labels, rail, scale, cue, head, box, marks ----------
function render(){
  if (!isOpen()) return;
  const d = T.data, pb = S.pb;
  tape.querySelectorAll('[data-zoom]').forEach(b => b.classList.toggle('on', !T.custom && Number(b.dataset.zoom) === T.zoom));
  tape.querySelector('[data-tp="skip"]').classList.toggle('on', skipQuiet());
  placeFrame();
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
  keyed($('tpRail'), reelMarks().filter(m => xOf(m.t) >= 16 && xOf(m.t) <= width()), (el, m) => {
    el.className = `notch ${m.type}`;
    el.style.left = xOf(m.t) + 'px';
    el.title = `${plain(m.t)} ${m.type} ${m.detail}`;
    el.setAttribute('aria-label', `${m.type} at ${plain(m.t)}`);
  });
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
  const c = shownCue();
  cue.hidden = !c;
  if (c){ const a = xOf(c.in), b = xOf(c.out); cue.style.left = a + 'px'; cue.style.width = Math.max(2, b - a) + 'px'; }
  play.hidden = !pb;
  if (pb){ const a = xOf(pb.v_start), b = xOf(pb.v_end); play.style.left = a + 'px'; play.style.width = Math.max(2, b - a) + 'px'; }
  let line = '';
  if (c){
    const w = c.out - c.in, sp = pb ? pb.speed : T.speed, dur = durationFor(w, sp === 'real' && w > REAL_MAX ? '1' : sp);
    line = `<b>${plain(c.in)}</b> to <b>${S.cue && S.cue.out === 'now' && !(T.drag && T.drag.cue) && !held(T.dropped) ? 'now' : plain(c.out)}</b> · ${length(w)} · ${Math.round(w / dur)}X · about ${length(dur)}`;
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
      ${pb.skip && performance.now() - pb.skip.at < 2500 ? `<div class="row ff">Fast-forward ${plain(pb.skip.from)} to ${plain(pb.skip.to)}</div>` : ''}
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
const TYPE_LEGEND = { burst: 'Burst', gap: 'No data', lost: 'Lost', back: 'Back', stale: 'Stale', fresh: 'Fresh', silent: 'Silent',
                      link: 'Link', desk: 'Desk', error: 'Error', trace: 'Trace' };
function renderMarks(){
  const marks = reelMarks();
  keyed($('tpMarks'), marks, (el, m) => {
    el.dataset.t = m.t;
    const html = `<span class="t">${plain(m.t)}</span><span class="ty ${m.type}">${TYPE_LEGEND[m.type] || m.type}${m.n > 1 ? ' x' + m.n : ''}</span>${esc(String(m.detail).slice(0, 28))}`;
    if (el.dressed !== html){ el.dressed = html; el.className = 'key mark'; el.innerHTML = html; }
  });
  if (!marks.length) $('tpMarks').innerHTML = '<span class="lg">None in the record</span>';
  placeReel();
  lightHot();
}

// ---------- the reel: every mark in time order, sliding with the window (docs/spec/P8d-marks.md 4.2) ----------
const strip = $('tpStrip'), reel = $('tpMarks'), anchorLine = $('tpAnchor');
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const FREE = 0.05;                              // a view within this much of the whole record has nowhere to go
function reelGeometry(){
  const keys = [...reel.querySelectorAll(':scope > [data-key]')];
  if (!keys.length || !T.view || T.oldest === null) return null;
  const lo = T.oldest, n = now(), total = reel.scrollWidth, W = strip.clientWidth;
  // (time, place in the reel): both ends of the record and each key's centre, rising in both
  const pts = [[lo, 0]];
  keys.forEach(k => pts.push([clamp(Number(k.dataset.t), lo, n), k.offsetLeft + k.offsetWidth / 2]));
  pts.push([n, total]);
  return { keys, pts, lo, n, total, W, max: Math.max(0, total - W), free: n - lo - span() <= FREE * span() };
}
// linear between neighbours; from = 0 reads time to place, 1 place to time
function along(pts, v, from){
  const to = 1 - from;
  let i = 1;
  while (i < pts.length - 1 && pts[i][from] < v) i++;
  const a = pts[i - 1], b = pts[i], d = b[from] - a[from];
  return d > 0 ? a[to] + (clamp(v, a[from], b[from]) - a[from]) / d * (b[to] - a[to]) : a[to];
}
// the window's anchor: the oldest end of the record with the window there, now with the window at now
function windowAnchor(g){
  if (T.atNow) return g.n;
  return clamp(g.lo + (T.view.from - g.lo) * (g.n - g.lo) / (g.n - g.lo - span()), g.lo, g.n);
}
// while playing and following: the last mark the head has passed (a mark just picked counts as reached)
function headMark(g){
  const picked = pickedNow(), at = Math.max(vnow(), picked ? picked.t : -Infinity);
  let i = 0;
  while (i < g.keys.length - 1 && Number(g.keys[i + 1].dataset.t) <= at) i++;
  return i;
}
function placeReel(){
  if (!isOpen()) return;
  const g = reelGeometry();
  if (!g){ reel.style.transform = ''; anchorLine.hidden = true; return; }
  let offset, line = null;
  if (S.pb && T.follow){                        // stepped: it moves when the head passes a mark, never glides
    const i = headMark(g);
    offset = clamp(g.pts[i + 1][1] - g.W / 2, 0, g.max);
    line = g.pts[i + 1][1] - offset;
  } else if (g.free){
    offset = T.reelAt = clamp(T.swipedFree ? T.reelAt : g.max, 0, g.max);
  } else if (T.put && T.put.from === T.view.from){
    // just swiped: it stays under the finger (marks at the same instant share a time but not a place)
    offset = clamp(T.put.offset, 0, g.max);
    line = offset * g.total / g.max - offset;
  } else {
    // the line stands as far across the row as the anchor is along the reel, so it only ever moves one way
    const place = along(g.pts, windowAnchor(g), 0);
    offset = g.max ? place * g.max / g.total : 0;
    line = place - offset;
  }
  reel.style.transform = `translateX(${-offset}px)`;
  reel.dataset.offset = offset;
  anchorLine.hidden = line === null;
  if (line !== null) anchorLine.style.left = clamp(line, 0, g.W - 2) + 'px';
  g.keys.forEach(k => { const t = Number(k.dataset.t); k.classList.toggle('in', t >= T.view.from && t <= T.view.to + 1); });
}
// a swipe puts the reel at `offset` and brings the window with it
function scrollReel(offset){
  const g = reelGeometry();
  if (!g || !g.max) return;
  offset = clamp(offset, 0, g.max);
  T.follow = false;
  if (g.free){ T.reelAt = offset; T.swipedFree = true; }
  else {
    const w = span(), at = along(g.pts, offset * g.total / g.max, 1);
    const from = g.lo + (at - g.lo) * (g.n - g.lo - w) / (g.n - g.lo);
    T.view = { from, to: from + w };
    clampView();
    T.put = { from: T.view.from, offset };
  }
  placeFrame(); draw(); render();
}
let swipe = null;
strip.addEventListener('pointerdown', (e) => {
  e.stopPropagation();
  T.swiped = false;
  swipe = { x: e.clientX, offset: Number(reel.dataset.offset) || 0, moved: false };
});
strip.addEventListener('pointermove', (e) => {
  if (!swipe) return;
  const dx = e.clientX - swipe.x;
  if (!swipe.moved){
    if (Math.abs(dx) <= 5) return;
    swipe.moved = T.swiped = true;              // from here it is a swipe: the key under the finger never plays
    strip.setPointerCapture(e.pointerId);
  }
  scrollReel(swipe.offset - dx);
});
const swipeEnd = () => { if (swipe && swipe.moved) query(); swipe = null; };
strip.addEventListener('pointerup', swipeEnd);
strip.addEventListener('pointercancel', swipeEnd);
strip.addEventListener('wheel', (e) => {
  e.preventDefault();
  scrollReel((Number(reel.dataset.offset) || 0) + (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY));
  query();
}, { passive: false });
// pointing at a key lights its notch on the rail, and the other way round
function lightHot(){
  tape.querySelectorAll('#tpRail [data-key], #tpMarks [data-key]').forEach(el => el.classList.toggle('hot', el.dataset.key === T.hot));
}
[$('tpRail'), strip].forEach(box => {
  box.addEventListener('pointerover', (e) => { const el = e.target.closest('[data-key]'); T.hot = el ? el.dataset.key : null; lightHot(); });
  box.addEventListener('pointerleave', () => { T.hot = null; lightHot(); });
});

// ---------- go to a date and time ----------
const when = $('tpWhen'), goKey = tape.querySelector('[data-tp="go"]');
const localValue = (t) => { const d = new Date(t * 1000); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };
function openGoto(){
  const show = when.hidden;
  when.hidden = goKey.hidden = !show;
  if (show){
    const t = T.cursor ?? (S.pb ? vnow() : S.cue ? S.cue.in : T.view.to - span() / 2);
    when.value = localValue(t);
    when.min = localValue(T.data && T.data.oldest ? T.data.oldest : now() - WEEK);
    when.max = localValue(now());
    when.focus();
  }
}
function goTo(){
  const t = new Date(when.value).getTime() / 1000;
  if (!isFinite(t)) return;
  const n = now(), oldest = T.data && T.data.oldest ? T.data.oldest : n - WEEK, at = Math.max(oldest, Math.min(n, t));
  const w = span();
  T.view = { from: Math.min(at - w / 2, n - w), to: Math.min(at + w / 2, n) };     // the moment in the middle of the tape
  clampView(); T.follow = false;
  cueAround(at);
  T.cursor = at;
  when.hidden = goKey.hidden = true;
  placeFrame(); query();
}
when.addEventListener('keydown', (e) => {
  if (e.key === 'Enter'){ e.preventDefault(); goTo(); }
  else if (e.key === 'Escape'){ e.preventDefault(); e.stopPropagation(); when.hidden = goKey.hidden = true; }
});
const skipQuiet = () => (S.prefsState || {}).skip_quiet !== false;

// ---------- actions ----------
// the mark last played: stepping starts from it while the playback is still its own (the head starts before it)
function pickedNow(){
  const p = T.picked, pb = S.pb;
  if (!p) return null;
  return held(p) || (pb && pb.kind === 'landmark' && p.t >= pb.v_start && p.t <= pb.v_end) ? p : null;
}
function playMark(m){
  T.picked = { key: m.key, t: m.t, at: performance.now() };
  T.follow = true;
  send({ action: 'landmark_play', t: m.t, span: CUE_LEN[T.zoom] });
}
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
  const list = reelMarks(), picked = pickedNow(), i = picked ? list.findIndex(m => m.key === picked.key) : -1;
  let m;
  if (i >= 0) m = list[i + dir];
  else {
    const g = reelGeometry(), at = S.pb ? vnow() : g ? windowAnchor(g) : T.view.to;
    m = dir > 0 ? list.find(x => x.t > at + 1) : [...list].reverse().find(x => x.t < at - 1);
  }
  if (m) playMark(m);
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
  else if (b.dataset.key){
    if (T.swiped && b.closest('#tpStrip')){ T.swiped = false; return; }
    const m = allMarks().find(x => x.key === b.dataset.key);
    if (m) playMark(m);
  }
  else if (b.dataset.tp === 'live') live();
  else if (b.dataset.tp === 'close') setTape(false);
  else if (b.dataset.tp === 'goto') openGoto();
  else if (b.dataset.tp === 'go') goTo();
  else if (b.dataset.tp === 'skip') send({ action: 'set_pref', key: 'skip_quiet', value: !skipQuiet() });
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
  if (!T.drag){ T.cursor = t; $('tpCursor').hidden = false; $('tpCursor').style.left = x + 'px'; renderBox(); return; }
  const dr = T.drag;
  dr.moved = dr.moved || Math.abs(e.clientX - dr.x0) > 5;
  if (!dr.moved) return;
  const first = T.data && T.data.oldest !== null ? T.data.oldest : -Infinity;     // nothing to cue before the record
  if (dr.what === 'span') dr.cue = { in: Math.max(first, Math.min(snap(dr.t0), snap(t))), out: Math.min(now(), Math.max(snap(dr.t0), snap(t))) };
  else if (dr.what === 'in' || dr.what === 'out'){
    const c = shownCue();
    dr.cue = dr.what === 'in' ? { in: Math.max(first, Math.min(t, c.out - 10)), out: c.out } : { in: c.in, out: Math.min(now(), Math.max(t, c.in + 10)) };
  } else if (dr.what === 'head'){ dr.seek = Math.max(S.pb.v_start, Math.min(S.pb.v_end, t)); $('tpHead').style.left = xOf(dr.seek) + 'px'; }
  renderCue();
});
tracksEl.addEventListener('pointerleave', () => { if (!T.drag){ T.cursor = null; $('tpCursor').hidden = true; renderBox(); } });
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
    if (dr.cue && dr.cue.out - dr.cue.in >= 10){
      T.dropped = { ...dr.cue, at: performance.now() };
      setTimeout(() => { if (isOpen()) renderCue(); }, HOLD_MS + 20);
      send({ action: 'cue', in: dr.cue.in, out: dr.cue.out >= now() - 1 ? 'now' : dr.cue.out });
    }
    if (dr.what === 'head' && dr.seek !== undefined){
      T.sought = { at: performance.now(), pb: S.pb };      // every playback event makes a new S.pb
      send({ action: 'playback_seek', v: dr.seek });
    }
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
    if (!(T.drag && T.drag.what === 'head') && !(held(T.sought) && T.sought.pb === pb)) head.style.left = xOf(vnow()) + 'px';
    if (T.follow){
      const g = T.oldest === null ? null : reelGeometry(), passed = g ? String(headMark(g)) : '';
      if (passed !== T.passed){ T.passed = passed; placeReel(); }
    }
    const ht = $('tpHeadTime');
    if (ht) ht.innerHTML = stamp(vnow());
    const ff = pb.skip && performance.now() - pb.skip.at < 2500 ? pb.skip : null;
    let band = $('tpSkipBand');
    if (ff && !band){ band = document.createElement('div'); band.id = 'tpSkipBand'; band.className = 'tp-skip'; tracksEl.appendChild(band); renderBox(); }
    if (band){
      if (ff){ band.style.left = xOf(ff.from) + 'px'; band.style.width = Math.max(2, xOf(ff.to) - xOf(ff.from)) + 'px'; }
      else { band.remove(); renderBox(); }
    }
  }
  requestAnimationFrame(tick);
}
export function playbackChanged(){
  if (!isOpen()) return;
  if (S.pb && T.follow) followHead(false);
  render();
}
export function cueChanged(){ T.dropped = null; if (isOpen()){ draw(); render(); } }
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
    'l': live, 'L': live, 'g': openGoto, 'G': openGoto,
    'n': () => { setZoom(T.zoom, null, true); T.follow = false; }, 'N': () => { setZoom(T.zoom, null, true); T.follow = false; },
    'Escape': () => { if (T.drag){ T.drag = null; renderCue(); } else if (!S.moduleOpen) setTape(false); else return false; },
  }[k];
  if (!act) return;
  if (act() === false) return;
  e.preventDefault();
  e.stopPropagation();                         // the tape owns these keys while it is open (capture phase)
}, true);
