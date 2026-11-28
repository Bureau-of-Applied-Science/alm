// Shared state of the page. The engine owns the truth (ARCHITECTURE 17); this is only what the page needs to
// draw it. Every module imports from here; nothing here imports another module.
export const params = new URLSearchParams(location.search);
export const screensaver = params.has('screensaver');
export const token = params.get('token');
export const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
export const $ = (id) => document.getElementById(id);

// log text is untrusted: escape before it goes anywhere near innerHTML
export const esc = (v) => String(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export const levelColor = { info:'var(--accent-info)', warn:'var(--accent-warn)', error:'var(--accent-error)', debug:'var(--accent-debug)' };

export const S = {
  present: true,
  livePaused: false,
  held: false,                 // streams on screen are held (timeline paused or live paused)
  pb: null,                    // the playback anchor, or null (clock.js)
  tail: null,                  // the clock outliving a playback (clock.js)
  flaggedReason: 'away',
  flaggedCount: 0,
  pendingCatchId: null,
  openDetailId: null,
  lensState: null, prefsState: null, traceState: { field: null },
  links: {}, meters: [], feeds: {}, screen: '',
  socketUp: false, glassImage: false,
  cue: null, tapeOpen: false, skippedBy: [],
  moduleOpen: false,
};

// families and their glyphs (DESIGN 4.9): shape says where from, colour says how bad
export const FAMILIES = ['security', 'web', 'network', 'system', 'jobs', 'data', 'mail', 'app'];
export const GLYPH = { security:'▲', web:'●', network:'◆', system:'■', jobs:'▬', data:'▼', mail:'✚', app:'○' };
export const streamEls = new Map();   // id -> { el, laneIdx, translateAnim, innerAnim, caught, entry }

// Hooks one module fills for another, so there are no import cycles through state.
export const hooks = {
  streamsChanged() {},         // the number of streams on the glass changed
  transportChanged() {},       // playback or live pause changed
  stateChanged() {},           // anything the module shows changed
  tapeState() {},              // the tape redraws what depends on lens, trace, playback, cue
};

let sender = () => {};
export function setSender(fn) { sender = fn; }
export function send(msg) { sender(JSON.stringify(msg)); }
