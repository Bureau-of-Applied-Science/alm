// A WebSocket look-alike for the static demo: the same few members socket.js uses, backed by the engine worker
// (worker.js). socket.js imports this only when the built page sets window.ALM_DEMO. Never closes, never retries.
// It also runs the loading card (docs/spec/P10b-loading-card.md): four stages, an elapsed readout, and the clock's
// glitch on the way out. The socket opens only when the glitch is over, so the rain starts after the card is gone.
const OPEN = 1;
const HOLD_MS = 300, GLITCH_MS = 540;                      // the clock's own numbers (clock.js glitchOut)
const NAMES = ['Runtime', 'Engine', 'History', 'Live'];
const card = document.getElementById('demoStart');
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const hold = new URLSearchParams(location.search).has('hold');   // freeze at stage 2 for audits and pictures
let worker = null, done = 0, failed = false, timer = 0;

const $ = (id) => document.getElementById(id);
const fmt = (ms) => { const s = Math.floor(ms / 1000); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

function paint(){                                          // done = stages complete; the next one is working
  if (!card) return;
  const cur = failed || done >= NAMES.length ? -1 : done;
  const mark = (el, i) => {
    el.classList.toggle('done', i < done);
    el.classList.toggle('cur', i === cur);
    el.classList.toggle('fail', failed && i === done);
  };
  card.querySelectorAll('.lamps span').forEach(mark);
  card.querySelectorAll('.seg span').forEach(mark);
  $('demoMeta').textContent = done >= NAMES.length ? '4/4 ' + NAMES[3] : (done + 1) + '/4 ' + NAMES[done];
}
function startClock(){
  if (!card) return;
  const tick = () => { $('demoTime').textContent = fmt(performance.now()); };
  tick();
  timer = setInterval(tick, 250);
}
function stopClock(){ clearInterval(timer); if (card) $('demoTime').textContent = fmt(performance.now()); }
function fail(text){
  if (!card || failed) return;
  failed = true; stopClock(); paint();
  $('demoState').textContent = 'Start failed';
  const err = $('demoErr'); err.textContent = text; err.hidden = false;
  card.classList.add('failed');
}

function engine(){
  if (!worker){
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    worker.onerror = (e) => fail(e.message || 'the engine could not start');
  }
  return worker;
}

startClock();
if (hold){ done = 2; }
paint();

export class DemoSocket extends EventTarget {
  constructor(){
    super();
    this.readyState = 0;
    if (hold) return;                                      // the card stays up; no engine
    const w = engine();
    w.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === '_stage'){ done = Math.max(done, msg.n); paint(); return; }
      if (msg.type === '_failed'){ fail(msg.text); return; }
      if (msg.type === '_ready'){ this.finish(); return; }
      if (this.readyState === OPEN) this.dispatchEvent(new MessageEvent('message', { data: ev.data }));
    });                                                    // engine events before the socket opens are dropped: the snapshot covers them
  }
  finish(){
    done = NAMES.length; stopClock(); paint();
    const open = () => {
      if (card) card.classList.add('hidden');
      this.readyState = OPEN;
      this.dispatchEvent(new Event('open'));
      worker.postMessage(JSON.stringify({ action: '_hello' }));
    };
    if (reduced || !card){ open(); return; }               // reduced motion: a plain hide, no hold, no glitch
    setTimeout(() => {
      card.classList.add('glitch');
      setTimeout(open, GLITCH_MS);
    }, HOLD_MS);
  }
  send(data){ if (this.readyState === OPEN) worker.postMessage(data); }
}
DemoSocket.OPEN = OPEN;
