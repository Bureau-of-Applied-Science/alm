// The old chrome: header (brand, live dot, filter chips, presence pill), status line, flagged badge, timeline
// column. Replaced by the control module in P4 step 4.
import { S, streamEls, hooks, send, $ } from './state.js';
import { WIN_LABEL, togglePause } from './clock.js';

const statusText = $('statusText'), flaggedBadge = $('flaggedBadge'), presenceBtn = $('presenceToggle');
const liveDot = $('liveDot'), tlControls = $('tlControls');

function updateStatus(){
  const activeCount = streamEls.size;
  statusText.textContent = S.present && S.livePaused
    ? `paused — ${activeCount} held`
    : S.present
    ? `streaming — ${activeCount} active`
    : `away — banking flagged entries only`;
}
hooks.streamsChanged = updateStatus;

export function linkUp(on){
  liveDot.classList.toggle('offline', !on);
  if (!on) statusText.textContent = 'disconnected, retrying';
}

document.querySelectorAll('.chip[data-level]').forEach(btn => {
  btn.addEventListener('click', () => send({action:'set_filter', level: btn.dataset.level}));
});
presenceBtn.addEventListener('click', () => send({action:'toggle_presence'}));
flaggedBadge.addEventListener('click', (e) => {
  e.stopPropagation();
  if (S.flaggedReason === 'paused') send({action:'live_resume'});
  else if (S.flaggedReason === 'playback') send({action:'playback_stop'});   // back to live, banked entries replay
  else if (!S.present) send({action:'toggle_presence'});
});
export function showFlagged(count, reason){
  S.flaggedReason = reason || 'away';
  S.flaggedCount = count;
  if (count > 0){
    flaggedBadge.textContent = S.flaggedReason === 'paused'
      ? `${count} held back — click to resume`
      : S.flaggedReason === 'playback'
      ? `${count} live since — click for live` : `${count} flagged while away — click to replay`;
    flaggedBadge.classList.remove('hidden');
  } else flaggedBadge.classList.add('hidden');
}
export function hideFlagged(){ flaggedBadge.classList.add('hidden'); }

export function applyFilterUI(level){
  document.querySelectorAll('.chip[data-level]').forEach(b => b.classList.toggle('active', b.dataset.level === level));
}
export function applyPresenceUI(isPresent){
  S.present = isPresent;
  presenceBtn.classList.toggle('away', !S.present);
  presenceBtn.innerHTML = S.present ? '<span class="pip"></span>At desk' : '<span class="pip"></span>Away';
  updateStatus();
}

hooks.transportChanged = () => {
  const pb = S.pb;
  tlControls.querySelectorAll('[data-win]').forEach(b => {
    b.classList.toggle('tl-on', !!pb && !pb.flagged_only && WIN_LABEL[pb.window_s] === b.dataset.win);
  });
  tlControls.classList.toggle('live', !!pb || S.livePaused);
  $('tlStop').classList.toggle('hidden', !pb);
  $('tlPause').textContent = (pb ? pb.paused : S.livePaused) ? 'Resume' : 'Pause';
};

tlControls.querySelectorAll('[data-win]').forEach(b => b.addEventListener('click', (e) => {
  e.stopPropagation(); send({action:'playback', window:b.dataset.win}); setTlOpen(false);
}));
$('tlPause').addEventListener('click', (e) => { e.stopPropagation(); togglePause(); });
$('tlStop').addEventListener('click', (e) => { e.stopPropagation(); send({action:'playback_stop'}); });

// the controls are one faint toggle; it opens a column of keys on tap and closes itself a few seconds after the last touch
let tlCloseTimer;
function setTlOpen(on){
  tlControls.classList.toggle('open', on);
  $('tlLabel').setAttribute('aria-expanded', String(on));
  clearTimeout(tlCloseTimer);
  if (on) tlCloseTimer = setTimeout(() => setTlOpen(false), 6000);   // not :hover, which sticks after a touch
}
$('tlLabel').addEventListener('click', (e) => { e.stopPropagation(); setTlOpen(!tlControls.classList.contains('open')); });
tlControls.addEventListener('click', () => { if (tlControls.classList.contains('open')) setTlOpen(true); });
