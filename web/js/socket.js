// The WebSocket: connect, reconnect with backoff, and hand every engine event to the module that draws it.
// Every snapshot starts from a clean slate, so a reconnect cannot duplicate or strand streams.
import { S, screensaver, token, setSender, $ } from './state.js';
import { spawnStream, applyCatch, applyRelease, applyDismiss, removeStream, clearStreams, setTrace, applyLens } from './rain.js';
import { closeDetail, showExplanation } from './inspect.js';
import { setPlayback, setLivePaused, updateClock } from './clock.js';
import { linkUp, showFlagged, hideFlagged, applyFilterUI, applyPresenceUI } from './chrome.js';
import { desk } from './screensaver.js';

const proto = location.protocol === 'https:' ? 'wss' : 'ws';
const wsUrl = `${proto}://${location.host}/ws` + (token ? `?token=${encodeURIComponent(token)}` : '');
const offlineEl = $('ssOffline');
let ws = null, retryMs = 500, openedReported = false;
setSender((data) => { if (ws && ws.readyState === WebSocket.OPEN) ws.send(data); });

function resetStreams(){
  clearStreams();
  S.pendingCatchId = null;
  closeDetail();
  hideFlagged();
}

export function connect(){
  ws = new WebSocket(wsUrl);
  ws.addEventListener('open', () => {
    retryMs = 500;
    if (screensaver && !openedReported){ openedReported = true; desk('opened', 'screensaver opened'); }
    linkUp(true);
    offlineEl.classList.add('hidden');
  });
  ws.addEventListener('close', () => {
    linkUp(false);
    if (screensaver) offlineEl.classList.remove('hidden');
    setTimeout(connect, retryMs);
    retryMs = Math.min(retryMs * 2, 15000);
  });
  ws.addEventListener('message', onMessage);
}

function onMessage(ev){
  const msg = JSON.parse(ev.data);
  switch (msg.type){
    case 'snapshot':
      resetStreams();
      applyFilterUI(msg.filter);
      applyPresenceUI(msg.present);
      showFlagged(msg.flagged_count, msg.flagged_reason);
      S.livePaused = !!msg.live_paused;
      setPlayback(msg.playback, 'snapshot');
      S.lensState = msg.lens || null; S.prefsState = msg.prefs || null; setTrace(msg.trace);
      msg.streams.forEach(entry => {
        spawnStream(entry, entry.elapsed);
        // spawnStream positions at entry.elapsed; freeze there. No detail panel: pendingCatchId is unset.
        if (entry.dismiss_elapsed !== null && entry.dismiss_elapsed !== undefined) applyDismiss(entry.id);
        else if (entry.caught) applyCatch(entry.id, entry.elapsed);
      });
      break;
    case 'spawn': spawnStream(msg, 0); break;
    case 'catch': applyCatch(msg.id, msg.elapsed); break;
    case 'explain': showExplanation(msg); break;
    case 'release': applyRelease(msg.id); break;
    case 'dismiss': applyDismiss(msg.id); break;
    case 'exit': removeStream(msg.id); break;
    case 'presence': applyPresenceUI(msg.present); break;
    case 'filter': applyFilterUI(msg.level); break;
    case 'flagged_count': showFlagged(msg.count, msg.reason); break;
    case 'live_pause': setLivePaused(msg.paused); break;
    case 'playback':
      if (msg.state === 'stop' || msg.state === 'end') setPlayback(null, msg.state); else setPlayback(msg);
      break;
    case 'lens': S.lensState = msg; break;
    case 'lens_hidden': if (S.lensState) S.lensState.hidden = msg.count; break;
    case 'prefs': S.prefsState = msg.prefs; break;
    case 'trace': setTrace(msg); break;
    case 'lens_applied': applyLens(msg); break;
    case 'playback_stats': if (S.pb){ S.pb.skipped = msg.skipped; updateClock(); } break;
  }
}
