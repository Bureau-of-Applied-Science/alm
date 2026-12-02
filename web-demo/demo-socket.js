// A WebSocket look-alike for the static demo: the same few members socket.js uses, backed by the engine worker
// (worker.js). socket.js imports this only when the built page sets window.ALM_DEMO. Never closes, never retries.
const OPEN = 1;
const startEl = document.getElementById('demoStart');
const textEl = document.getElementById('demoStartText');
let worker = null;

function engine(){
  if (!worker){
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    worker.onerror = (e) => fail(e.message || 'the engine could not start');
  }
  return worker;
}
function fail(text){
  if (textEl){ textEl.textContent = 'The demo engine could not start: ' + text; startEl.classList.add('failed'); }
}

export class DemoSocket extends EventTarget {
  constructor(){
    super();
    this.readyState = 0;
    const w = engine();
    w.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === '_progress'){ if (textEl) textEl.textContent = msg.text; return; }
      if (msg.type === '_failed'){ fail(msg.text); return; }
      if (msg.type === '_ready'){
        this.readyState = OPEN;
        if (startEl) startEl.classList.add('hidden');
        this.dispatchEvent(new Event('open'));
        w.postMessage(JSON.stringify({ action: '_hello' }));
        return;
      }
      this.dispatchEvent(new MessageEvent('message', { data: ev.data }));
    });
  }
  send(data){ if (this.readyState === OPEN) worker.postMessage(data); }
}
DemoSocket.OPEN = OPEN;
