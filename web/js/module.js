// CM-1, the control module (DESIGN 5.10, docs/spec/P4-module-glass.md section 4). It renders engine state only
// and sends actions; it decides nothing. Folded: the plate (model, lamps, counter). Unfolded: the banks.
import { S, hooks, send, esc, reduceMotion, $ } from './state.js';
import { WIN_LABEL, togglePause } from './clock.js';
import { renderLens, nextLens } from './lens.js';
import { setTape, isOpen as tapeOpen } from './tape.js';

const cm = $('cm'), plate = $('cmPlate'), counter = $('cmCounter'), counterLegend = $('cmCounterLegend');
const WINDOWS = ['5m', '30m', '1h', '6h', '12h', '24h'];

// ---------- folding: a timer, not :hover (hover sticks after a touch) ----------
let foldTimer = 0;
// milliseconds, or 0: by default it stays open until it is closed (preference module_autofold)
const foldAfter = () => { const p = S.prefsState || {}; return p.module_autofold ? 1000 * (p.module_fold_s || 30) : 0; };
let foldSet = 0;                                       // the setting the running timer was started with
function poke(){
  clearTimeout(foldTimer);
  foldSet = foldAfter();
  if (S.moduleOpen && foldSet) foldTimer = setTimeout(() => setOpen(false), foldSet);
}
// Opening: the plate extends to the module's full width, then the banks slide up above it. Closing is the
// reverse: the banks slide down into the plate, then the plate draws back to its folded width. A new toggle
// mid-way cancels the running sequence and starts from where things stand.
const banks = $('cmBanks');
const WIDEN_MS = 170, SLIDE_MS = 210, EASE = 'cubic-bezier(0.25, 0.8, 0.3, 1)';
let seq = 0, running = [];
const openWidth = () => Math.min(820, window.innerWidth - 88);
function stopRunning(){ running.forEach(a => a.cancel()); running = []; banks.classList.remove('sliding'); }
function play(el, frames, ms){
  const a = el.animate(frames, { duration: ms, easing: EASE });
  running.push(a);
  return a.finished.catch(() => null);
}
export function setOpen(on){
  on = !!on;
  if (on === S.moduleOpen){ poke(); return; }
  S.moduleOpen = on;
  plate.setAttribute('aria-expanded', String(on));
  poke();
  const my = ++seq;
  const w0 = cm.getBoundingClientRect().width;
  stopRunning();
  if (reduceMotion){ cm.classList.toggle('open', on); render(); return; }
  if (on){
    cm.classList.remove('open');                       // from where it stands (folded, or mid-close) to full width
    play(cm, [{ width: w0 + 'px' }, { width: openWidth() + 'px' }], WIDEN_MS).then(() => {
      if (my !== seq) return;
      cm.classList.add('open');
      render();
      const h = banks.getBoundingClientRect().height;
      banks.classList.add('sliding');
      play(banks, [{ height: '0px' }, { height: h + 'px' }], SLIDE_MS).then(() => { if (my === seq) banks.classList.remove('sliding'); });
    });
  } else {
    const h = cm.classList.contains('open') ? banks.getBoundingClientRect().height : 0;
    banks.classList.add('sliding');
    const slid = h ? play(banks, [{ height: h + 'px' }, { height: '0px' }], SLIDE_MS) : Promise.resolve();
    slid.then(() => {
      if (my !== seq) return;
      banks.classList.remove('sliding');
      const wide = cm.getBoundingClientRect().width;
      cm.classList.remove('open');
      const folded = cm.getBoundingClientRect().width;
      play(cm, [{ width: Math.max(wide, w0) + 'px' }, { width: folded + 'px' }], WIDEN_MS);
    });
  }
}
plate.addEventListener('click', (e) => { if (!counter.contains(e.target)) { e.stopPropagation(); setOpen(!S.moduleOpen); } });
cm.addEventListener('click', (e) => { e.stopPropagation(); poke(); });
cm.addEventListener('pointerdown', poke);
$('lTrace').addEventListener('click', (e) => { e.stopPropagation(); poke(); send({action:'trace_clear'}); });
document.addEventListener('click', (e) => { if (S.moduleOpen && !cm.contains(e.target)) setOpen(false); });

// ---------- the counter: banked warn/error; clicking it is the old badge's action ----------
const COUNTER_LEGEND = { playback: 'Live since', paused: 'Held', away: 'Away' };
counter.addEventListener('click', (e) => {
  e.stopPropagation();
  if (!S.flaggedCount){ setOpen(!S.moduleOpen); return; }   // nothing held: it is part of the plate
  if (S.flaggedReason === 'paused') send({action:'live_resume'});
  else if (S.flaggedReason === 'playback') send({action:'playback_stop'});   // back to live, banked entries replay
  else if (!S.present) send({action:'toggle_presence'});
});
export function showFlagged(count, reason){
  S.flaggedReason = reason || 'away';
  S.flaggedCount = count || 0;
  render();
}
export function applyPresenceUI(isPresent){ S.present = isPresent; render(); }
export function linkUp(on){ S.socketUp = on; render(); }

// ---------- TRANSPORT ----------
function act(name){
  if (name === 'hold') togglePause();
  else if (name === 'live'){ if (S.pb) send({action:'playback_stop'}); else if (S.livePaused) send({action:'live_resume'}); else if (!S.present) send({action:'toggle_presence'}); }
  else if (name === 'away') send({action:'toggle_presence'});
  else if (name === 'tape'){ setTape(!tapeOpen()); setOpen(false); }
}
cm.querySelectorAll('[data-act]').forEach(k => k.addEventListener('click', () => act(k.dataset.act)));
cm.querySelectorAll('[data-win]').forEach(k => k.addEventListener('click', () => {
  send({action:'playback', window:k.dataset.win});
  setOpen(false);                                       // choosing a window folds the module
}));
function nextWindow(){                                  // T: live -> 5m -> ... -> 24h -> live (the TUI's cycle)
  const cur = S.pb && !S.pb.flagged_only ? WIN_LABEL[S.pb.window_s] : null;
  const i = cur ? WINDOWS.indexOf(cur) : -1;
  if (i + 1 < WINDOWS.length) send({action:'playback', window: WINDOWS[i + 1]});
  else send({action:'playback_stop'});
}

// ---------- GLASS (DESIGN 4.8): a preference of the screen, so every client shows the same ----------
const GLASSES = ['g1', 'g2', 'g3', 'g4'];
let shownGlass = null;
function applyGlass(){
  const p = S.prefsState || {};
  let g = p.glass || 'g1';
  if (g === 'g4' && !S.glassImage) g = 'g1';           // no picture on this screen: the default glass
  const b = document.body;
  GLASSES.forEach(x => b.classList.toggle(x, x === g));
  [1, 2, 3].forEach(d => b.classList.toggle('dim' + d, d === (p.dim || 1)));
  if (shownGlass !== null && shownGlass !== g){        // a cut, not a cross-fade
    b.classList.remove('cut'); void b.offsetWidth; b.classList.add('cut');
    setTimeout(() => b.classList.remove('cut'), 200);
  }
  shownGlass = g;
}
function nextGlass(){
  const avail = GLASSES.filter(g => g !== 'g4' || S.glassImage);
  const cur = (S.prefsState && S.prefsState.glass) || 'g1';
  send({action:'set_pref', key:'glass', value: avail[(avail.indexOf(cur) + 1) % avail.length]});
}
cm.querySelectorAll('[data-glass]').forEach(k => k.addEventListener('click', () => {
  if (k.disabled) return;
  send({action:'set_pref', key:'glass', value:k.dataset.glass});
  setOpen(false);                                       // choosing a glass folds the module
}));
cm.querySelectorAll('[data-dim]').forEach(k => k.addEventListener('click', () => send({action:'set_pref', key:'dim', value:Number(k.dataset.dim)})));

// ---------- LINK ----------
function linkRows(){
  const now = Date.now() / 1000;
  const rows = Object.entries(S.links).map(([name, l]) => {
    const cls = l.state === 'ok' ? 'on' : l.state === 'retrying' ? 'blink' : '';
    const ago = l.last ? Math.max(0, Math.round(now - l.last)) : null;
    const note = l.version && l.version > 2 ? `<span class="note">Protocol v${l.version}: update this screen</span>` : '';
    return `<span class="lamp ${cls}"><i></i>${esc(name)}</span><span class="readout">Last <b>${ago === null ? '--' : ago + ' s'}</b></span>${note}<span class="sep"></span>`;
  });
  if (!rows.length) rows.push('<span class="lamp"><i></i>No source</span><span class="sep"></span>');
  rows.push(`<span class="readout">Screen <b>${esc(S.screen || '-')}</b></span>`);
  return rows.join('');
}
// ---------- rendering ----------
const lit = (el, on, blink) => { el.classList.toggle('on', !!on && !blink); el.classList.toggle('blink', !!blink); };
// a lit TRACE lamp says what is traced and is its off switch: the traced value may never cross the glass again
function traceLamp(){
  const b = $('lTrace'), v = S.traceState.field ? String(S.traceState.value) : '';
  lit(b, !!v);
  b.disabled = !v;                                       // unlit it is only a lamp: a tap goes to the plate
  $('lTraceVal').textContent = v;
  if (v){ b.title = `Tracing ${v}: tap to stop`; b.setAttribute('aria-label', `stop tracing ${v}`); }
  else { b.removeAttribute('title'); b.removeAttribute('aria-label'); }
}
export function render(){
  const pb = S.pb;
  const links = Object.values(S.links);
  const allOk = S.socketUp && links.length > 0 && links.every(l => l.state === 'ok');
  const retrying = S.socketUp && links.some(l => l.state === 'retrying') && !links.some(l => l.state === 'down');
  lit($('lLink'), allOk, retrying);
  lit($('lLive'), S.present && !S.livePaused && !pb);
  lit($('lHold'), false, S.livePaused || (pb && pb.paused));
  lit($('lAway'), !S.present);
  traceLamp();
  if (foldAfter() !== foldSet) poke();                 // changed on the options page: applies to an open module too
  applyGlass();
  const full = !!pb && !pb.flagged_only && ['window', 'range', 'landmark', 'trace'].includes(pb.kind);
  document.body.classList.toggle('playing', !!pb);       // scanlines warm toward replay amber (glass files)
  document.body.classList.toggle('full-replay', full && ((S.prefsState || {}).replay_badge || 'mixed') === 'mixed');
  hooks.tapeState();
  const n = S.flaggedCount;
  counter.textContent = n > 99 ? '99+' : String(n).padStart(2, '0');
  counter.classList.toggle('on', n > 0);
  counterLegend.textContent = n > 0 ? COUNTER_LEGEND[S.flaggedReason] || '' : '';
  if (!S.moduleOpen) return;
  // transport
  cm.querySelector('[data-act="hold"]').classList.toggle('on', S.livePaused || !!(pb && pb.paused));
  cm.querySelector('[data-act="live"]').classList.toggle('on', S.present && !S.livePaused && !pb);
  cm.querySelector('[data-act="away"]').classList.toggle('on', !S.present);
  cm.querySelector('[data-act="tape"]').classList.toggle('on', tapeOpen());
  cm.querySelectorAll('[data-win]').forEach(k => k.classList.toggle('on', !!pb && !pb.flagged_only && WIN_LABEL[pb.window_s] === k.dataset.win));
  renderLens();
  const p = S.prefsState || {};
  cm.querySelectorAll('[data-glass]').forEach(k => {
    k.classList.toggle('on', (p.glass || 'g1') === k.dataset.glass);
    if (k.dataset.glass === 'g4'){
      k.disabled = !S.glassImage;
      k.innerHTML = S.glassImage ? '<span class="code">G4</span>Image' : '<span class="code">G4</span>No image';
    }
  });
  cm.querySelectorAll('[data-dim]').forEach(k => k.classList.toggle('on', (p.dim || 1) === Number(k.dataset.dim)));
  $('linkRows').innerHTML = linkRows();
}
hooks.transportChanged = render;
hooks.stateChanged = render;
setInterval(() => { if (S.moduleOpen) $('linkRows').innerHTML = linkRows(); }, 1000);

// ---------- keys: M module, Space hold (clock.js), L lens, T window, A away, Escape fold ----------
window.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input, textarea')) return;
  const k = e.key.toLowerCase();
  if (k === 'm') setOpen(!S.moduleOpen);
  else if (k === 'l') nextLens();
  else if (k === 't') nextWindow();
  else if (k === 'g') nextGlass();
  else if (k === 'a') send({action:'toggle_presence'});
  else if (e.key === 'Escape' && S.moduleOpen && S.openDetailId === null) setOpen(false);
  else return;
  poke();
});
