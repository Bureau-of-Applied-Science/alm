// The rain: lanes, streams and their animations, catch/release/dismiss, ghosts and traced marks, hold easing.
import { S, streamEls, esc, hooks, send, reduceMotion, $, GLYPH } from './state.js';
import { openDetail, closeDetail } from './inspect.js';

const LANE_HEIGHT = 44;
const OVERLAP_AT = 0.72;
const lanesCol = $('lanesCol');

// ---------- lanes (purely local rendering concept, independent of server) ----------
let laneEls = [], laneNextAvailable = [], zCounter = 0;
export function buildLanes(){
  const h = lanesCol.parentElement.clientHeight;
  const laneCount = Math.max(4, Math.floor(h / LANE_HEIGHT));
  lanesCol.innerHTML = '';
  laneEls = []; laneNextAvailable = new Array(laneCount).fill(0);
  for (let i=0;i<laneCount;i++){
    const d = document.createElement('div'); d.className='lane'; d.style.height=(100/laneCount)+'%';
    lanesCol.appendChild(d); laneEls.push(d);
  }
}
function freeLaneIndex(){
  const now = performance.now();
  const candidates = [];
  for (let i=0;i<laneNextAvailable.length;i++) if (now >= laneNextAvailable[i]) candidates.push(i);
  if (!candidates.length) return -1;
  return candidates[Math.floor(Math.random()*candidates.length)];
}

// the message, with the traced value marked where it appears (escaped piece by piece)
function msgHtml(entry){
  const t = S.traceState;
  const v = t.field && entry.traced ? String(t.value) : '';
  if (!v || !entry.message.includes(v)) return esc(entry.message);
  return entry.message.split(v).map(esc).join(`<mark>${esc(v)}</mark>`);
}
export function setTrace(t){
  S.traceState = t && t.field ? t : { field: null };
  document.body.classList.toggle('tracing', !!S.traceState.field);
}
// a lens, solo or trace change acting on streams already on the glass (engine-computed, lens_applied)
export function applyLens(msg){
  const mark = (ids, fn) => (ids || []).forEach(id => { const rec = streamEls.get(id); if (rec) fn(rec); });
  mark(msg.ghost, rec => { rec.entry.ghost = true; rec.el.classList.add('ghost'); });
  mark(msg.unghost, rec => { rec.entry.ghost = false; rec.el.classList.remove('ghost'); });
  mark(msg.traced, rec => { rec.entry.traced = true; rec.el.classList.add('traced');
                            rec.el.querySelector('.msg').innerHTML = msgHtml(rec.entry); });
  mark(msg.untraced, rec => { rec.entry.traced = false; rec.el.classList.remove('traced');
                              rec.el.querySelector('.msg').innerHTML = msgHtml(rec.entry); });
  (msg.dismiss || []).forEach(applyDismiss);
}

// ---------- rendering a stream ----------
export function spawnStream(entry, elapsedSeconds){
  const idx = freeLaneIndex();
  if (idx === -1) return; // this client's local lane budget is full - just skip it visually
  const lane = laneEls[idx];
  const el = document.createElement('div');
  el.className = 'stream lvl-' + entry.level + (entry.replay ? ' replay' : '') + (entry.ghost ? ' ghost' : ' fresh')
    + (entry.traced ? ' traced' : '');
  if (entry.ghost) el.setAttribute('aria-hidden', 'true');
  el.style.zIndex = ++zCounter;
  // the family's glyph in the level colour (DESIGN 4.9): shape says where from, colour says how bad. ALM's own
  // entries keep the bar: they come from the instrument, not from a family.
  const glyph = entry.source === 'alm' || entry.source === 'desk' ? '▍' : (GLYPH[entry.family] || GLYPH.app);
  el.innerHTML = `
    <span class="glyph" aria-hidden="true">${glyph}</span><span class="head">${esc(entry.level.toUpperCase())}</span>
    <span class="src">${esc(entry.source)}</span>
    <span class="msg-wrap"><span class="msg">${msgHtml(entry)}</span></span>
  `;
  lane.appendChild(el);

  const laneWidth = lane.clientWidth || 800;
  const elWidth = el.offsetWidth;
  const durationMs = entry.duration * 1000;
  const remainingMs = Math.max(0, durationMs - elapsedSeconds*1000);

  laneNextAvailable[idx] = performance.now() + remainingMs * OVERLAP_AT * (entry.ghost ? 0.4 : 1);   // ghosts give the lane back early

  const rec = { el, laneIdx: idx, translateAnim:null, innerAnim:null, caught:false, entry };
  streamEls.set(entry.id, rec);

  if (!reduceMotion){
    const startPx = laneWidth - (laneWidth+elWidth+60) * (elapsedSeconds*1000/durationMs);
    rec.translateAnim = el.animate(
      [{ transform:`translate(${startPx}px,-50%)` }, { transform:`translate(-${elWidth+30}px,-50%)` }],
      { duration: remainingMs, easing:'linear', fill:'forwards' }
    );
    const msgSpan = el.querySelector('.msg');
    const wrapEl = el.querySelector('.msg-wrap');
    const overflow = msgSpan.scrollWidth - wrapEl.clientWidth;
    wrapEl.classList.toggle('overflow', overflow > 0);
    if (overflow > 0){
      const revealMs = durationMs*0.90, revealDelayMs = durationMs*0.04;
      const already = Math.max(0, elapsedSeconds*1000 - revealDelayMs);
      const remainingReveal = Math.max(50, revealMs - already);
      const startOffset = Math.min(overflow+24, (overflow+24) * (already/revealMs));
      rec.innerAnim = msgSpan.animate(
        [{ transform:`translateX(-${startOffset}px)` }, { transform:`translateX(-${overflow+24}px)` }],
        { duration: remainingReveal, easing:'linear', fill:'forwards' }
      );
    }
  }
  rec.translateAnim && (rec.translateAnim.onfinish = () => removeStream(entry.id));
  if (S.held) [rec.translateAnim, rec.innerAnim].forEach(x => x && x.pause());
  if (reduceMotion){
    el.style.left = '50%'; el.style.transform = 'translate(-50%,-50%)';
    el.animate([{opacity:0},{opacity:1},{opacity:1},{opacity:0}], {duration:3200, easing:'ease-in-out'});
    setTimeout(()=>removeStream(entry.id), remainingMs);
  }

  el.addEventListener('click', (e) => {
    e.stopPropagation();
    if (rec.entry.ghost) return;                     // shape only: nothing to read (the engine refuses it too)
    // already caught elsewhere (or by a snapshot): the engine won't re-broadcast, so open detail directly
    if (rec.caught){ openDetail(entry); return; }
    S.pendingCatchId = entry.id;
    send({action:'catch', id: entry.id});
  });

  hooks.streamsChanged();
}

export function removeStream(id){
  const rec = streamEls.get(id);
  if (!rec) return;
  rec.el.remove();
  streamEls.delete(id);
  hooks.streamsChanged();
}

export function applyCatch(id, elapsedSeconds){
  const rec = streamEls.get(id);
  if (!rec) return;
  rec.caught = true;
  rec.el.classList.add('caught');
  rec.translateAnim && rec.translateAnim.pause();
  rec.innerAnim && rec.innerAnim.pause();
  if (id === S.pendingCatchId){
    S.pendingCatchId = null;
    openDetail(rec.entry);
  }
}

export function applyRelease(id){
  const rec = streamEls.get(id);
  if (!rec){ if (S.openDetailId === id) closeDetail(); return; }
  rec.caught = false;
  rec.el.classList.remove('caught');
  if (!S.held){ rec.translateAnim && rec.translateAnim.play(); rec.innerAnim && rec.innerAnim.play(); }
  if (S.openDetailId === id) closeDetail();
}

export function applyDismiss(id){
  const rec = streamEls.get(id);
  if (!rec) return;
  rec.caught = false;
  rec.el.classList.remove('caught');
  rec.translateAnim && rec.translateAnim.pause();
  rec.innerAnim && rec.innerAnim.pause();
  const from = Number(getComputedStyle(rec.el).opacity) || 1;     // a ghost fades from its own faintness
  const fade = rec.el.animate([{opacity:from},{opacity:0}], {duration:650, easing:'ease-in', fill:'forwards'});
  fade.onfinish = () => removeStream(id);
  if (S.openDetailId === id) closeDetail();
}

export function clearStreams(){
  streamEls.forEach(rec => rec.el.remove());
  streamEls.clear();
  laneNextAvailable.fill(0);
}

export const replaysOnScreen = () => { for (const r of streamEls.values()) if (r.entry.replay) return true; return false; };

// Pausing holds the streams on screen. The engine freezes their clocks at once; here they ease to a stop (and
// ease back up on resume) instead of freezing dead. Caught streams are already still.
let rampRaf = 0;
function eachAnim(fn){ streamEls.forEach(rec => { if (!rec.caught) [rec.translateAnim, rec.innerAnim].forEach(a => a && fn(a)); }); }
export function syncHold(instant){
  const want = !!(S.pb && S.pb.paused) || S.livePaused;
  if (want === S.held) return;
  S.held = want;
  cancelAnimationFrame(rampRaf);
  if (instant || reduceMotion){ eachAnim(a => { a.playbackRate = 1; want ? a.pause() : a.play(); }); return; }
  const t0 = performance.now(), ms = want ? 800 : 500;
  if (!want) eachAnim(a => { a.playbackRate = 0.001; a.play(); });
  const step = () => {
    const k = Math.min(1, (performance.now() - t0) / ms);
    const rate = want ? (1 - k) * (1 - k) : k * k;          // decelerate into the stop, accelerate out of it
    eachAnim(a => { a.playbackRate = Math.max(rate, 0.001); });
    if (k < 1) rampRaf = requestAnimationFrame(step);
    else if (want) eachAnim(a => { a.pause(); a.playbackRate = 1; });
  };
  step();
}
