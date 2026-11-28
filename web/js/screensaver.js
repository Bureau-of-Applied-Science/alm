// Screensaver mode (?screensaver=1): desk events, the exit swipe and Escape, cursor hiding. The extension contract
// (the URL, the dismiss and note messages) is fixed (ARCHITECTURE 14).
import { S, params, screensaver, send } from './state.js';

if (screensaver) document.body.classList.add('ss');

// ---------- desk events (screensaver only) ----------
// Someone touching the machine while the saver is up is worth knowing about later. These go to the engine's
// history (timeline playback only, never the live view) and to the extension's activity log.
const DESK_QUIET_MS = Number(params.get('deskquiet')) || 30000;   // quiet gap that makes the next input notable
const loadedAt = performance.now();
let lastInputAt = loadedAt;
const humanQuiet = (ms) => { const m = Math.round(ms / 60000); return m >= 120 ? `${(m/60).toFixed(1)}h` : m >= 1 ? `${m}m` : `${Math.round(ms/1000)}s`; };
export function desk(kind, detail){
  send({action:'desk', kind, detail});
  try { if (params.get('ext') && window.chrome && chrome.runtime && chrome.runtime.sendMessage)
    chrome.runtime.sendMessage(params.get('ext'), {type:'note', what:'desk ' + kind, detail:{text:detail}}, () => void chrome.runtime.lastError); } catch(e){}
}
function noticeInput(type){
  const now = performance.now();
  if (now - loadedAt < 2000) return;                     // a freshly opened window gets synthetic pointer events
  const quiet = now - lastInputAt;
  lastInputAt = now;
  if (quiet >= DESK_QUIET_MS) desk('input', `input after ${humanQuiet(quiet)} quiet (${type})`);
}
if (screensaver){
  window.addEventListener('pointerdown', (e) => noticeInput(e.pointerType || 'pointer'), true);
  window.addEventListener('pointermove', (e) => noticeInput(e.pointerType || 'pointer'), true);
  window.addEventListener('keydown', () => noticeInput('key'), true);
  window.addEventListener('wheel', () => noticeInput('wheel'), true);
}

// ---------- screensaver exit ----------
// Leave with an inward swipe that starts at any screen edge (touch, pen or mouse-drag), or Escape.
// Ordinary mouse movement, clicks and keys do NOT leave: streams are interactive here.
if (screensaver){
  const EDGE = 24, SWIPE = 64;
  const ext = params.get('ext');
  const canTell = () => !!(ext && window.chrome && chrome.runtime && chrome.runtime.sendMessage);
  const tell = (msg) => { try { if (canTell()) chrome.runtime.sendMessage(ext, msg, () => void chrome.runtime.lastError); } catch(e){} };
  const leave = (why) => {
    document.title = 'ALM-EXIT';
    desk('dismissed', why.kind === 'edge-swipe' ? `dismissed by edge swipe from ${why.edge} (${why.pointerType})` : 'dismissed by Escape');
    // Let the websocket frame go out first. The extension closes the window (and releases keep-awake) on the
    // message; closing ourselves first would race it, so window.close() is only a delayed fallback.
    setTimeout(() => tell({type:'dismiss', why}), canTell() ? 150 : 0);
    setTimeout(() => { try { window.close(); } catch(e){} }, canTell() ? 850 : 150);
  };
  // A few throttled breadcrumbs for the extension's activity log (options page), so a surprise
  // dismissal can be traced to what the device actually delivered. Not sent for ordinary moves.
  let notes = 0;
  const note = (what, detail) => { if (notes++ < 30) tell({type:'note', what, detail}); };
  const edgeOf = (x, y) => x <= EDGE ? 'left' : x >= innerWidth - EDGE ? 'right' : y <= EDGE ? 'top' : y >= innerHeight - EDGE ? 'bottom' : null;

  let track = null;
  window.addEventListener('pointerdown', (e) => {
    const edge = edgeOf(e.clientX, e.clientY);
    track = edge ? { id:e.pointerId, edge, x:e.clientX, y:e.clientY } : null;
    if (edge) note('edge-touch', {type:e.pointerType, x:Math.round(e.clientX), y:Math.round(e.clientY), edge, vw:innerWidth, vh:innerHeight});
  }, true);
  window.addEventListener('pointermove', (e) => {
    if (!track || e.pointerId !== track.id) return;
    const dx = e.clientX - track.x, dy = e.clientY - track.y;
    const inward = { left:dx, right:-dx, top:dy, bottom:-dy }[track.edge];
    const along = (track.edge === 'left' || track.edge === 'right') ? Math.abs(dy) : Math.abs(dx);
    if (inward >= SWIPE && inward > along){
      const why = { kind:'edge-swipe', edge:track.edge, pointerType:e.pointerType, from:[Math.round(track.x), Math.round(track.y)],
                    to:[Math.round(e.clientX), Math.round(e.clientY)], viewport:[innerWidth, innerHeight], dpr:devicePixelRatio };
      track = null; leave(why);
    }
  }, true);
  window.addEventListener('pointercancel', (e) => { note('pointercancel', {type:e.pointerType}); track = null; }, true);
  window.addEventListener('pointerup', () => { track = null; }, true);
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && S.openDetailId === null && !S.moduleOpen) leave({kind:'escape', trusted:e.isTrusted});
  });
  document.addEventListener('visibilitychange', () => note('visibility', {state:document.visibilityState}));
  window.addEventListener('pagehide', () => note('pagehide', {}));
  window.addEventListener('blur', () => note('blur', {}));
  window.addEventListener('fullscreenchange', () => note('fullscreenchange', {fs:!!document.fullscreenElement}));

  // hide the cursor after 3s without movement
  let calmTimer;
  const stir = () => { document.body.classList.remove('calm'); clearTimeout(calmTimer);
    calmTimer = setTimeout(() => document.body.classList.add('calm'), 3000); };
  window.addEventListener('pointermove', stir, true); stir();
}
