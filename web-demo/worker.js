// The demo's engine thread: loads the vendored Pyodide, unpacks the alm package, runs bridge.py.
// Messages in: JSON strings the page would have sent over the WebSocket. Messages out: JSON strings the engine
// would have sent, plus {type:'_stage', n} as each of the four loading stages completes (1 runtime, 2 engine
// unpacked, 3 history seeded by bridge.py, 4 is the _ready message). (docs/spec/P10-pages-demo.md 4.2)
import { loadPyodide } from './pyodide/pyodide.mjs';

let recv = null;
const queued = [];

self.onmessage = (ev) => {
  if (recv) recv(ev.data); else queued.push(ev.data);
};

const stage = (n) => self.postMessage(JSON.stringify({ type: '_stage', n }));

try {
  const py = await loadPyodide({ indexURL: new URL('./pyodide/', import.meta.url).href });
  stage(1);
  const zip = await (await fetch(new URL('./alm-py.zip', import.meta.url))).arrayBuffer();
  py.unpackArchive(zip, 'zip', { extractDir: '/app' });
  stage(2);
  const src = await (await fetch(new URL('./bridge.py', import.meta.url))).text();
  await py.runPythonAsync(src);
  await py.globals.get('start')();
  recv = py.globals.get('receive');
  for (const m of queued.splice(0)) recv(m);
} catch (e) {
  self.postMessage(JSON.stringify({ type: '_failed', text: String(e && e.message || e) }));
}
