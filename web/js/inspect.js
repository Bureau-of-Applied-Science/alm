// The inspect view: what a caught entry is and why it is there.
import { S, streamEls, esc, levelColor, send, $ } from './state.js';

const detailPanel = $('detailPanel');

export function openDetail(entry){
  S.openDetailId = entry.id;
  const color = levelColor[entry.level];
  detailPanel.innerHTML = `
    <div class="dp-top">
      <span class="dp-level" style="color:${color}; border-color:${color};">${esc(entry.level)}</span>
      <button class="dp-close" id="dpClose">×</button>
    </div>
    <div class="dp-meta"><span>${esc(entry.ts)}</span><span>${esc(entry.source)}</span></div>
    <div class="dp-msg">${esc(entry.message)}</div>
    <div class="dp-explain" id="dpExplain"></div>
    <div class="dp-hint">Tap outside to let it drift on.</div>
  `;
  detailPanel.classList.remove('hidden');
  $('dpClose').onclick = () => send({action:'release', id: entry.id});
  send({action:'explain', id: entry.id});
}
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
