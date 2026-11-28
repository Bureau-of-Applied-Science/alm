// The inspect view (DESIGN 5.1, 5.11): what a caught entry is and why it is there, with TRACE keys for the values
// it carries and REPLAY ITS 24H while a trace is set. It renders engine state and sends actions.
import { S, streamEls, esc, send, $, GLYPH } from './state.js';

const detailPanel = $('detailPanel');
const TRACEABLE = ['ip', 'user', 'path'];
let shown = null;                                   // the entry on display

function keys(entry){
  const f = entry.fields || {}, t = S.traceState, out = [];
  for (const field of TRACEABLE){
    if (f[field] === undefined || f[field] === null || f[field] === '') continue;
    const v = String(f[field]), on = t.field === field && String(t.value) === v;
    out.push(`<button class="key${on ? ' on' : ''}" data-trace="${field}" data-value="${esc(v)}"><b>Trace</b>${esc(v)}</button>`);
  }
  if (t.field) out.push(`<button class="key" data-replay24><b>Replay its 24h</b></button>`);
  out.push(`<button class="key" id="dpClose"><b>Let go</b></button>`);
  return out.join('');
}
export function renderKeys(){
  const box = detailPanel.querySelector('.dp-keys');
  if (box && shown) box.innerHTML = keys(shown);
}

export function openDetail(entry){
  S.openDetailId = entry.id;
  shown = entry;
  const fam = entry.source === 'alm' ? 'alm' : (entry.family || 'app');
  detailPanel.innerHTML = `
    <div class="dp-meta"><span class="lv-${esc(entry.level)}">${esc(entry.level)}</span>
      <span class="fam">${fam === 'alm' ? '' : (GLYPH[fam] || '') + ' '}${esc(fam)}</span>
      <span class="src">${esc(entry.source)}</span><span>${esc(entry.ts)}</span>${entry.replay ? '<span>Replay</span>' : ''}</div>
    <div class="dp-msg lv-${esc(entry.level)}">${esc(entry.message)}</div>
    <div class="dp-explain" id="dpExplain"></div>
    <div class="dp-keys">${keys(entry)}</div>
    <div class="dp-hint">Tap outside, or Escape, to let it drift on.</div>
  `;
  detailPanel.classList.remove('hidden');
  send({action:'explain', id: entry.id});
}
detailPanel.addEventListener('click', (e) => {
  const k = e.target.closest('button');
  if (!k || S.openDetailId === null) return;
  if (k.id === 'dpClose') send({action:'release', id: S.openDetailId});
  else if (k.dataset.trace){
    const t = S.traceState, on = t.field === k.dataset.trace && String(t.value) === k.dataset.value;
    send(on ? {action:'trace_clear'} : {action:'trace', field: k.dataset.trace, value: k.dataset.value});
  } else if (k.hasAttribute('data-replay24')) send({action:'playback', window:'24h', trace:true});
});
// what the entry is and why it is there; written once per kind of entry (explain.py) and looked up by the engine
export function showExplanation(msg){
  const box = $('dpExplain');
  if (!box || msg.id !== S.openDetailId) return;
  box.innerHTML = msg.found
    ? `<div class="dp-cat">${esc(msg.category)}</div><div class="dp-title">${esc(msg.title)}</div>
       <div class="dp-row"><b>What</b><span>${esc(msg.what)}</span></div>
       <div class="dp-row"><b>Why</b><span>${esc(msg.why)}</span></div>`
    : `<div class="dp-cat">Not catalogued yet</div><div class="dp-row"><span>Nobody has written down what this kind of entry is. It will be explained on the next pass.</span></div>`;
}
export function closeDetail(){
  S.openDetailId = null;
  shown = null;
  detailPanel.classList.add('hidden');
  detailPanel.innerHTML = '';
}
window.addEventListener('keydown', (e) => {          // Escape backs out of a catch (DESIGN 5.2)
  if (e.key === 'Escape' && S.openDetailId !== null) send({action:'release', id: S.openDetailId});
});
document.addEventListener('click', (e) => {
  if (S.openDetailId === null) return;
  if (detailPanel.contains(e.target)) return;
  const rec = streamEls.get(S.openDetailId);
  if (rec && rec.el.contains(e.target)) return;
  send({action:'release', id: S.openDetailId});
});
