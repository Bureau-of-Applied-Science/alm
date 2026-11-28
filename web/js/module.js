// CM-1, the control module (DESIGN 5.10, docs/spec/P4-module-glass.md section 4). It renders engine state only
// and sends actions; it decides nothing. Folded: the plate (model, lamps, counter). Unfolded: the banks.
import { S, hooks, send, esc, $ } from './state.js';
import { WIN_LABEL, togglePause } from './clock.js';
import { renderLens, nextLens } from './lens.js';

const cm = $('cm'), plate = $('cmPlate'), counter = $('cmCounter'), counterLegend = $('cmCounterLegend');
const WINDOWS = ['5m', '30m', '1h', '6h', '12h', '24h'];

// ---------- folding: a timer, not :hover (hover sticks after a touch) ----------
let foldTimer = 0;
const foldAfter = () => 1000 * ((S.prefsState && S.prefsState.module_fold_s) || 6);
function poke(){ clearTimeout(foldTimer); if (S.moduleOpen) foldTimer = setTimeout(() => setOpen(false), foldAfter()); }
export function setOpen(on){
  S.moduleOpen = !!on;
  cm.classList.toggle('open', S.moduleOpen);
  plate.setAttribute('aria-expanded', String(S.moduleOpen));
  poke();
  render();
}
plate.addEventListener('click', (e) => { if (!counter.contains(e.target)) { e.stopPropagation(); setOpen(!S.moduleOpen); } });
cm.addEventListener('click', (e) => { e.stopPropagation(); poke(); });
cm.addEventListener('pointerdown', poke);
document.addEventListener('click', (e) => { if (S.moduleOpen && !cm.contains(e.target)) setOpen(false); });

// ---------- the counter: banked warn/error; clicking it is the old badge's action ----------
const COUNTER_LEGEND = { playback: 'Live since', paused: 'Held', away: 'Away' };
counter.addEventListener('click', (e) => {
  e.stopPropagation();
  if (!S.flaggedCount) return;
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
export function render(){
  const pb = S.pb;
  const links = Object.values(S.links);
  const allOk = S.socketUp && links.length > 0 && links.every(l => l.state === 'ok');
  const retrying = S.socketUp && links.some(l => l.state === 'retrying') && !links.some(l => l.state === 'down');
  lit($('lLink'), allOk, retrying);
  lit($('lLive'), S.present && !S.livePaused && !pb);
  lit($('lHold'), false, S.livePaused || (pb && pb.paused));
  lit($('lAway'), !S.present);
  lit($('lTrace'), !!S.traceState.field);
  const n = S.flaggedCount;
  counter.textContent = String(Math.min(n, 99)).padStart(2, '0');
  counter.classList.toggle('on', n > 0);
  counterLegend.textContent = n > 0 ? COUNTER_LEGEND[S.flaggedReason] || '' : '';
  if (!S.moduleOpen) return;
  // transport
  cm.querySelector('[data-act="hold"]').classList.toggle('on', S.livePaused || !!(pb && pb.paused));
  cm.querySelector('[data-act="live"]').classList.toggle('on', S.present && !S.livePaused && !pb);
  cm.querySelector('[data-act="away"]').classList.toggle('on', !S.present);
  cm.querySelectorAll('[data-win]').forEach(k => k.classList.toggle('on', !!pb && !pb.flagged_only && WIN_LABEL[pb.window_s] === k.dataset.win));
  renderLens();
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
  else if (k === 'a') send({action:'toggle_presence'});
  else if (e.key === 'Escape' && S.moduleOpen && S.openDetailId === null) setOpen(false);
  else return;
  poke();
});
