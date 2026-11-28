// TL-1, the playback clock (DESIGN 5.6). The engine sends an anchor (virtual_now, rate, paused); the clock is
// derived here, never ticked from the server. Also the one pause for both modes.
import { S, hooks, send, reduceMotion, $ } from './state.js';
import { syncHold, replaysOnScreen } from './rain.js';

const tlClock = $('tlClock');
export const WIN_LABEL = {300:'5m', 1800:'30m', 3600:'1h', 21600:'6h', 43200:'12h', 86400:'24h'};

function windowLabel(sec){
  if (WIN_LABEL[sec]) return WIN_LABEL[sec];
  if (sec < 90) return Math.round(sec) + 's';
  return sec >= 3600 ? (sec/3600).toFixed(1).replace(/\.0$/,'') + 'h' : Math.round(sec/60) + 'm';
}
export function vnow(){
  const pb = S.pb;
  if (!pb) return 0;
  if (pb.paused) return pb.v0;
  return Math.min(pb.v_end, pb.v0 + (performance.now() - pb.t0) / 1000 * pb.rate);
}
// The clock outlives the playback: it stays up (frozen at where it ended) for as long as replayed streams are
// still crossing the screen, including the banked live entries that are replayed on return.
let glitchTimer = 0;
function glitchOut(){                        // the clock's goodbye: break up, collapse, gone
  if (tlClock.classList.contains('glitch')) return;
  if (reduceMotion){ S.tail = null; renderTimeline(); return; }
  tlClock.classList.add('glitch');
  glitchTimer = setTimeout(() => { S.tail = null; tlClock.classList.remove('glitch'); renderTimeline(); }, 540);
}

export function setPlayback(p, how){
  const pb = S.pb;
  if (!p && pb) S.tail = { v: how === 'end' ? pb.v_end : vnow(), window_s: pb.window_s, v_start: pb.v_start, v_end: pb.v_end,
                           flagged_only: pb.flagged_only, kind: pb.kind, since: performance.now() };
  if (p){ S.tail = null; clearTimeout(glitchTimer); tlClock.classList.remove('glitch'); }
  S.pb = p ? { window_s:p.window_s, v_start:p.v_start, v_end:p.v_end, rate:p.rate, v0:p.virtual_now,
               t0:performance.now(), paused:!!p.paused, skipped:p.skipped || 0, flagged_only:!!p.flagged_only, kind:p.kind || 'window', speed:p.speed || '1',
               skip: p.state === 'skip' ? { from: p.skip_from, to: p.skip_to, at: performance.now() } : (pb && pb.skip) || null } : null;
  syncHold(how === 'snapshot');
  renderTimeline();
}
export function renderTimeline(){
  tlClock.classList.toggle('hidden', !S.pb && !S.tail);
  tlClock.classList.toggle('paused', !!(S.pb && S.pb.paused));
  hooks.transportChanged();
  updateClock();
}
export function updateClock(){
  const pb = S.pb, tail = S.tail;
  if (!pb && tail && performance.now() - tail.since > 1500 && !replaysOnScreen()){ glitchOut(); return; }
  const cur = pb || tail;
  if (!cur) return;
  const v = pb ? vnow() : tail.v, d = new Date(v * 1000);
  const hh = String(d.getHours()).padStart(2,'0'), mm = String(d.getMinutes()).padStart(2,'0');
  const otherDay = d.toDateString() !== new Date().toDateString();
  $('tlTime').textContent = (otherDay ? d.toLocaleDateString(undefined,{weekday:'short'}).toUpperCase() + ' ' : '') + hh + ':' + mm;
  // lit strip: 60 discrete segments (240 units, 4 per segment); it steps, it does not glide
  const frac = Math.max(0, Math.min(1, (v - cur.v_start) / (cur.v_end - cur.v_start)));
  $('tlRing').setAttribute('stroke-dashoffset', String(240 - Math.floor(frac * 60) * 4));
  $('tlFrom').textContent = cur.flagged_only ? 'Away' : '-' + windowLabel(cur.window_s);
  const catchup = cur.kind === 'catchup';
  $('tlPlate').textContent = catchup ? 'Catch-up' : 'Playback';
  let meta = cur.flagged_only ? 'SINCE YOU LEFT' : '-' + windowLabel(cur.window_s).toUpperCase();
  if (pb && catchup && !pb.paused){            // countdown to live: real seconds left in the replay
    const left = Math.max(0, Math.ceil((pb.v_end - v) / pb.rate));
    meta = `LIVE IN ${Math.floor(left / 60)}:${String(left % 60).padStart(2,'0')}`;
  }
  const ff = pb && pb.skip && performance.now() - pb.skip.at < 2500 ? pb.skip : null;   // a fast-forward just happened
  if (ff){ const m = Math.round((ff.to - ff.from) / 60); meta = 'FF +' + (m >= 60 ? `${Math.floor(m / 60)}H${String(m % 60).padStart(2, '0')}` : `${Math.max(1, m)}M`); }
  $('tlMeta').textContent = meta + (pb && pb.skipped && !ff ? ` +${pb.skipped}` : '')
    + (pb ? (pb.paused ? ' PAUSED' : '') : (catchup ? ' LIVE' : ' ENDED'));
  $('lampRun').classList.toggle('on', !!pb && !pb.paused);
  $('lampHold').classList.toggle('on', !!pb && pb.paused);
  $('lampAway').classList.toggle('on', !!cur.flagged_only);
  $('lampEnd').classList.toggle('on', !pb);
}
setInterval(updateClock, 200);

// one pause for both modes: a playing timeline pauses its replay, otherwise the live view holds (DESIGN 5.9)
export function togglePause(){
  const pb = S.pb;
  send({action: pb ? (pb.paused ? 'playback_resume' : 'playback_pause') : (S.livePaused ? 'live_resume' : 'live_pause')});
}
export function setLivePaused(on){
  S.livePaused = !!on;
  syncHold(false);
  renderTimeline();
  hooks.streamsChanged();
}
window.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && !e.repeat && !e.target.closest?.('input, textarea, button')){ e.preventDefault(); togglePause(); }
});
