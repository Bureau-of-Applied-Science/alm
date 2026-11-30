# ALM — Ambient Log Monitor
### Master design context for abstract recreation

This document specifies the *design* — the concept, visual language, interaction
rules, and architectural pattern — independent of any particular language,
framework, or codebase. Someone should be able to rebuild this faithfully from
this document alone, in whatever stack fits their situation. A reference
implementation exists (Python/Textual for terminal, FastAPI/WebSocket for web)
but it is one instantiation of this spec, not the spec itself.

---

## 1. Purpose & vision

ALM is an ambient, glanceable log monitor for a desk-bound developer/operator.
It is explicitly **not** a log viewer or a dashboard — it's peripheral-vision
software. The goal is to make "a lot is happening" or "it's quiet" legible
without reading anything, while still allowing any individual entry to be
caught and read in full on demand.

Long-term trajectory (not yet built, but the design should not foreclose it):
a local model watches the same underlying log/event sources, flags entries
that matter, and — while the user is away from the workstation — banks those
flagged entries instead of surfacing them live. On return, the banked entries
replay as a distinguishable catch-up sequence. The current implementation
mocks the "which entries matter" judgment with a simple severity heuristic
(warn/error) so the interaction shape can be validated before any real model
work happens.

End-state form factor: a dedicated monitor, always on, ambient. Accessible
both as a terminal application (so it can run headless, over SSH, close to
the actual log sources) and as a browser view (so it can sit on a second
monitor or be checked from anywhere) — both showing and controlling the
**same live state**, not two independent simulations that happen to look
alike.

---

## 2. Core metaphor: digital rain, reinterpreted

The reference is the Matrix "digital rain" effect, but the rules worth
stealing are not about the color green — they're structural:

1. **A cascade has a bright leading edge and a fading tail.** The head is
   "now"; the tail is "a moment ago," dissolving toward nothing.
2. **The cascade's length is fixed, not the content's.** A column doesn't get
   taller because there's more data — it cycles at a constant footprint. This
   is the direct answer to "what happens with a long log line": don't stretch
   the visual to fit the content; compress the content into a fixed visual
   budget and reveal it progressively.
3. **Density communicates state before anything is read.** A busy screen vs.
   a quiet one should be legible peripherally, at a glance, from across a
   room — this is the entire point of the ambient framing.

The orientation is rotated 90° from the literal reference: motion flows
**right to left** (horizontal), not top to bottom. This was a deliberate
choice, not an arbitrary translation — text still reads left-to-right while
exiting left, so nothing on screen ever reads backwards or upside down, which
a literal vertical translation would risk.

---

## 3. Terminology / glossary

| Term | Meaning |
|---|---|
| **Stream** | One log entry's live, animated representation. The unit of everything below. |
| **Lane** | A horizontal track a Stream travels along. Purely a rendering concept — see §8.3. |
| **Head** | The leading edge of a Stream (rightmost-arriving, or the tag/level marker). |
| **Reveal window** | The fixed-width budget a message's text is shown through; see §5.3. |
| **Catch** | User action: freeze a Stream in place and open its full detail. |
| **Release** | Resume a caught Stream from exactly where it was frozen. |
| **Dismiss** | Freeze a Stream in place, then fade it out and remove it — distinct from Release. |
| **Presence** | Whether the user is "at desk" (ambient mode) or "away" (banking mode). |
| **Flagged / banked** | An entry judged worth surfacing, held back while the user is away. |
| **Replay** | The visually-distinguished playback of banked entries on return. |
| **Fresh** | A brief highlighted state on a just-spawned Stream (see §7). |
| **Engine** | The single authoritative process/module owning all Stream state (see §8). |

---

## 4. Visual & motion language

### 4.1 Layout: lanes

The viewport is divided into horizontal lanes stacked to fill available
height. Each lane can host one Stream, or — under the overlap rule in §7 —
briefly two. More lanes = more concurrency visible at once; lane count is a
function of available space, not a fixed number, so a terminal with 30 rows
and a browser window with 15 apparent rows both feel proportionate to their
own real estate.

### 4.2 Motion: full traversal, constant speed

A Stream always travels the **entire** width of the viewport — fully
off-screen on the entering edge to fully off-screen on the exiting edge —
regardless of message length or duration. Speed is derived once from
`(viewport width + Stream footprint) / duration` and held constant for the
whole journey; it is linear, not eased, which reads as more mechanical/data-
like than a bouncy UI motion would.

**Design pitfall to avoid, stated explicitly because it was hit and fixed
during the reference build:** if your rendering system expresses position as
a *static offset* (e.g., "anchored at 100% of the container") *plus* an
*animated transform* on top of it, the two can silently compound and the
Stream will stop short of the far edge — appearing to "finish" mid-screen
rather than exit. Derive the full travel path from a **single** coordinate
model (one position variable driven by one continuous function of elapsed
time), not layered/stacked coordinate systems that both contribute
displacement on the same axis.

### 4.3 Truncation & the reveal window

Every message is shown through a fixed-width "reveal window" — a character
or pixel budget that does not grow with message length. If a message is
shorter than the window, it just sits there statically. If longer, the
window's contents scroll (marquee) continuously over roughly the Stream's
full lifetime, so the *rate* of reading through a long message is
proportional to its length, but the *footprint on screen* never is. This
motion should be continuous and linear — never finish early and freeze,
which reads as broken/cut-off rather than intentional.

This is the direct implementation of metaphor rule #2 in §2.

### 4.4 Fade: edges and dismissal

Two independent fade mechanisms:

- **Edge fade (ambient, position-based):** near both the entering and exiting
  edges of a lane, opacity ramps smoothly to zero, purely as a function of
  on-screen position — not a timer. This means it behaves correctly even if a
  Stream is paused mid-fade (it just stays exactly as faded as its position
  implies), and it never produces a hard, sudden cutoff. A Stream must remain
  interactive (catchable) at any opacity above ~0 — fading is not the same as
  becoming inert.
- **Dismiss fade (explicit, time-based):** triggered only by the Dismiss
  action (§6.3). The Stream freezes in place first, *then* fades to zero
  opacity over a short fixed duration (order of half a second), then is
  removed. This is deliberately different from edge fade — it's a distinct,
  intentional "this is going away now" signal, not ambient dissolution.

### 4.5 Color language: three separate channels

Do not let one visual property carry more than one meaning. Three independent
signals, each with its own color/treatment:

1. **Severity** (info/warn/error/debug, or your real taxonomy) — carried
   mainly by the head/tag and a tint on the message text itself. This is a
   property of the *content*.
2. **Interaction state** (caught/selected, cream since 2026-10-30) — a distinct accent color, not
   reused from severity, so "you are looking at this" never gets confused
   with "this is an error." A ring/glow/border treatment reads well.
3. **Freshness** (just arrived) — a brief brightness/glow pulse independent
   of both of the above, most valuable during lane overlap (§7) where it
   distinguishes the new arrival from the older, fading occupant beneath it.

Replay entries (§6.4) get their own fourth treatment (a distinct accent plus
an explicit tag/badge) so a replayed-from-history entry is never mistaken for
something happening live right now.

### 4.6 Atmosphere: scanlines and vignette

*Status: built 2026-10-29.*

The vignette and scanlines are part of the look and stay. The rule is that
**atmosphere never sits on top of text.** Only the edge fade (§4.4) may dim a
Stream, and it does so as a function of position alone.

- Render the vignette and scanlines on a layer *beneath* the Streams, not as
  an overlay blended over them. Today they are an overlay on `#app::after`,
  which darkens message text by up to ~55% near the edges, stacking on top of
  the edge fade, and that is what makes lines hard to read.
- Cap the vignette darkness well below the old value (target <= ~25% at the
  corners) so the background still reads as vignetted without competing with
  the edge fade.
- Acceptance check: a Stream at mid-lane renders its message at >= ~90% of
  full contrast; a Stream in the exit-fade zone is dimmed by the edge fade
  and nothing else.

### 4.7 House style: Bureau of Applied Science, cassette futurism

*Status: nameplate built 2026-10-30; the rest is direction for the clock and timeline restyle.*

ALM is a Bureau of Applied Science tool and reads as one piece of hardware.
The page is a digital display *inside* a physical chassis panel, so scanlines
stay (they belong to the display) while panel furniture is physical.

- **Name**: ALM, model ALM-1, "Ambient Log Monitor". Short form for the
  command and service (`alm`); the long form on plates and legends.
- **Nameplate** (built): Bureau mark and `ALM-1 AMBIENT LOG MONITOR` legend,
  behind the datafeed (ARCHITECTURE 12). It never takes input and never sits
  above text (same rule as 4.6).
- **Bureau palette** (from the site): amber `#C9740E`, burnt orange `#BA581C`,
  cream `#F9EDD9`; site ground `#FBF8F3`, raised `#F1ECE3`, rule `#97897A`,
  text `#1A1714`. Amber and burnt orange are the accent family for chassis
  furniture (plates, legends, control families). The level colors in 4.5
  stay as they are; chassis color must not be confused with level color.
- **Datastream palette** (revised 2026-10-30, from mockups in
  `temp/`, a general look and not law): a CRT glass of warm green-black
  (`#0B100D`) with phosphor-green data and amber for attention.
  info `#43A251` tag on `#58B264` text (muted phosphor green: pastel read as too pale, full saturation as too bright, 2026-10-30); warn amber `#F2A73B`; error
  hot orange-red `#EA5B34` (the only red-ish, kept apart from amber by hue,
  the stronger band and the head tag); debug dim green-gray `#6F8A76`.
  Warn and error lines sit on a soft phosphor band like a highlighted CRT
  line; info and debug do not. Text keeps the horizontal ghost smear plus a
  faint bloom. Channels stay separate (4.5): **caught** is cream
  `#F4E6C4`, **replay** is amber-gold `#E8B84A` (amber is preferred
  over teal; it sits close to warn, so the `REPLAY` badge and the head tag
  do the disambiguating; light gray is the fallback if that bites), and the
  clock module uses chassis amber `#E0951F`, not a data color. The TUI
  mirrors these values.
- **Type**: site uses Libre Franklin / Inter and system mono. Physical labels:
  tracked uppercase grotesk. Display content: the existing mono.
  Identifiers carry model codes and numbering (Bureau habit: `01`, `FIGURE 01`).
- **Tone of copy**: plain, direct, understated; uppercase short legends.
- **Cassette futurism rules to apply** (the brief is a source of ideas, not
  doctrine): physical hierarchy (chassis, subassemblies, controls), controls
  that each have a job and a legend, state shown by lamps and counters,
  discrete stepped motion (START, STOP, SEEK, HOLD) over eased motion,
  no glassmorphism. Built: the timeline clock (5.6) as a panel instrument.
- **Unobtrusive first.** The chassis furniture must stay quieter than the
  data. The clock sits *behind* the streams (z-index 0, no pointer events),
  so a passing entry is never covered. Add chassis detail only where it does
  not compete with a stream for attention. *Revised 2026-11-27:* quiet comes
  from size, position, weight and hue, never from low contrast; "faint until
  touched" is withdrawn for anything that carries text (4.10).

### 4.8 Glass (background chooser)

*Status: built 2026-11-27 (P4, `docs/spec/P4-module-glass.md`). G4 takes `~/.config/alm/glass.webp|jpg|png`; choosing a picture from the module is not built (spec ready, `docs/spec/P4b-glass-picture.md`).*

The background is the **glass** of the display: what the data is drawn on.
A screen has one glass at a time, chosen in the control module (5.10) and
shared by every client of that screen. Glasses carry codes like every other
Bureau part.

| Code | Name | Intent |
|---|---|---|
| G1 | PHOSPHOR | Today's look and the default: warm green-black, scanlines, vignette, nameplate. |
| G2 | BLACKOUT | True black, no scanlines, no nameplate. Night, OLED panels, dark rooms. |
| G3 | GRATICULE | G1 plus a faint measuring grid (chassis amber, about 5%) aligned to the lanes, like an oscilloscope at rest. |
| G4 | IMAGE | Your own picture beneath smoked glass: darkened and pulled toward green-black so the data still owns the screen. |

A separate **DIM** setting (three steps, 100, 70 and 45%) lowers data and
furniture together for night use.

Rules:
- A glass changes the ground only. Level, caught, replay and chassis colours
  (4.5, 4.7) are never part of a glass.
- Atmosphere never sits on top of text (4.6). Every glass must pass the 4.6
  acceptance check for all four levels; this is a test, not a judgment.
- Changing glass is a cut, not a cross-fade: two or three frames of roll, as
  when the clock engages. Reduced motion gets an instant change.

### 4.9 Families and glyphs (many sources at a glance)

*Status: families built 2026-11-27 (P2b); glyphs on streams and strips built 2026-11-27 (P4). Banded lanes not built.*

With five sources the small `src` label is enough. With forty it is not:
nobody reads a label peripherally. Every feed belongs to one of eight fixed
**families**, and each family has a **glyph**, a shape that replaces the thin
bar at the head of a stream.

| Glyph | Family | | Glyph | Family |
|---|---|---|---|---|
| ▲ | security | | ▬ | jobs |
| ● | web | | ▼ | data |
| ◆ | network | | ✚ | mail |
| ■ | system | | ○ | app |

ALM's own entries keep the plain bar.

- **Shape is a fourth channel** beside the three colour channels of 4.5:
  shape says *where from*, colour says *how bad*. The glyph is drawn in the
  level colour, so the two never compete. Shape is read before text, so a
  glance tells "the triangles are busy" without reading a word.
- The list is fixed at eight. A small vocabulary is what makes it readable;
  anything that fits nowhere is `app`.
- The module groups by family (5.11), the tape gives each busy family a
  track (5.12), and lenses address families before sources.
- **Banded lanes** (to be judged, not the default): an option to give each
  active family a band of adjacent lanes, so position as well as shape says
  where activity is. Bands are sized by recent volume and re-sized rarely,
  in steps, never while a stream is crossing.

### 4.10 Legibility (binding on every surface)

*Status: adopted 2026-11-27. Measured by `tools/legibility.py`; enforced by
`tests/test_legibility.py` since P4 (2026-11-27). Applies to the page, the module, the tape, the annunciator,
the inspect view, the extension's options page and the TUI's colours.*

**Why this exists.** The first module mockup used translucent chassis amber
for legends: `TRANSPORT` and `LENS` measured 2.3:1 against their plate and
could not be read at full brightness. Today's page has the same fault in
places (below). Quiet furniture had been made quiet by lowering contrast.
That is the wrong lever.

**The rule: quiet by size, position, weight and hue, never by contrast.**
Furniture stays quieter than the data (4.7) because it is smaller, set in
uppercase legends, placed at the edge, folded away when unused and drawn in
chassis amber rather than the bright data colours. Any text that is there to
be read is readable.

Floors, measured at DIM 1 against the actual surface behind the text:

| What | Floor |
|---|---|
| Functional text under 24 px (18.66 px bold) | contrast 4.5:1 |
| Functional text at or above that | 3:1 |
| Functional text size | 11 px minimum; 13 px for data on the glass |
| Letter spacing on 11 to 12 px uppercase legends | at most 0.16 em |
| Non-text state marks (lamp rings, key borders that show state, dial pointers) | 3:1 |

- **No `opacity` on anything containing functional text**, and no
  translucent text colour on a translucent plate. Plates that carry text get
  a solid (or 0.95 and above) background so the contrast is knowable.
- **Unlit is not invisible.** An unlit lamp is a ring at 3:1 with its legend
  at 4.5:1; lit adds fill and glow. A zero counter shows `00` at 4.5:1.
- **Emphasis by addition.** To make something stand out (a traced stream, a
  caught one, a lit lamp) add cream, glow or a mark to it; do not dim
  everything else below the floor. A trace desaturates the other streams, it
  does not fade them.
- **DIM is a whole-display dimmer** like a monitor's brightness knob. The
  floors are measured at DIM 1; dimming scales every colour together and is
  for dark rooms where the eye has adapted. Nothing may rely on DIM to be
  quiet.
- **Fonts are served by ALM**, not fetched from Google at run time (P4): a
  screen without internet otherwise falls back to a different face with
  different widths and weights, and legibility changes silently.

Text tokens (chassis, on the plate `#0b0f0c`):

| Token | Value | Contrast | Use |
|---|---|---|---|
| `--t-legend` | `#B8802E` | 5.7:1 | bank and plate legends, labels, detents, units |
| `--t-value` | `#E0951F` | 7.8:1 | lit values, active codes, lit lamp legends |
| `--t-key` | `#B9AB95` | 8.6:1 | key labels, body text in panels |
| `--t-key-on` | `#F9EDD9` | 16.7:1 | active key labels |
| `--t-off` | `#958A78` | 5.7:1 | unlit lamp legends, zero counters, muted strips |

Data on the glass (`#0B100D`): info `#58B264` 7.3:1, warn `#F2A73B` 9.5:1,
error tag `#EA5B34` 5.6:1, debug tag `#6F8A76` 5.1:1, source label `#A3B9A6`
9.2:1, replay `#E8B84A` 10.5:1. Two values in today's page fail and change:
debug *message* text `#4B5A4A` (2.6:1) becomes `#7F9283` (5.8:1), and
`--ink-dim` `#64776A` (4.0:1, used by the brand, filter chips and status
line) becomes `#7A8E7F` or leaves with the header in P4.

**Exempt, and marked so in the markup** (`data-decorative`, or the `.ghost`
class): the nameplate and its legend, ghost streams (5.11), scanlines and
graticule, and the lane edge fade (a stream is meant to dissolve at the
edges; it is readable across the middle of the glass).

**Baseline, 2026-11-27, today's page** (`tools/legibility.py web/index.html`):
the `TIMELINE` toggle 1.35:1 at 10 px; brand line, filter chips and status
line 4.0:1. The mockup (`docs/mockups/module.html`) passes in every state.

**How to check.** `.venv/bin/python tools/legibility.py <page or URL>
--state "<query>"` for each state you changed. From P4 it runs in the test
suite over every glass and every module state.

---

## 5. Interaction model

### 5.1 Catch

Clicking/selecting a Stream:
- Freezes it exactly where it is — position, reveal-window progress, and any
  in-progress fade all stop advancing.
- Suppresses the ambient edge-fade treatment while caught (it should read at
  full clarity regardless of where on screen it was caught).
- Opens a detail view: full untruncated message, timestamp, source, severity,
  and an **explanation**: a category, a one-line title, *what* the entry is and
  *why* it is there (5.8). No Release or Dismiss buttons; you leave by tapping
  outside, Escape, or the ×. (Changed 2026-10-30.)
- Catching a new Stream while one is already caught should release the
  previous one automatically — only one thing caught at a time.

### 5.2 Release

- Resumes motion and reveal-window progress from precisely where it left off.
  This requires **elapsed-time-preserving** pause semantics: record how much
  of the Stream's lifetime had elapsed at catch time, and on release, treat
  "now minus that elapsed amount" as the new effective start time — do not
  let paused time count against the Stream, and do not restart it from
  scratch.
- Triggered by: an explicit Release action, clicking anywhere outside both
  the detail view and the caught Stream itself, or a dedicated "back out"
  key (e.g. Escape).

### 5.8 Explanations (what is this and why is it here)

*Status: built 2026-10-30.*

The detail view answers the question a caught entry raises. Entries are
grouped by **signature**: source plus message with addresses, numbers, user
names and paths replaced by placeholders, so every `block TCP x -> :n` is one
kind of thing. Each kind gets one stored explanation (category, title, what,
why) in the history database, reused for every later entry of that kind, with
the entry's own values filled in (`{ip}`, `{n}`). Writing them is a **pass**
done by Claude over the signatures that `tools/explain.py todo` lists; the
file `knowledge/explanations.json` is the committed copy of those that name
nothing of the owner's (the rest stay in `~/.config/alm/explanations.json`).
Each fits the view without scrolling on a 1366x650 screen (limits and
writing rules: `docs/explaining.md`). Entries nobody has
explained yet show "Not catalogued yet". Later, an API key can fill misses
automatically at the lookup seam (`explain.lookup`) and mark them `by=api`.
Explanations describe the kind of event in general terms; they must not claim
facts about myserver that the log does not show.

### 5.9 Pausing the live view

*Status: built 2026-10-30.*

**Pause** (the first key under the lower-right timeline toggle, or Space; `p` in
the TUI) holds the live screen the way pausing a timeline does: the streams on
screen ease to a stop and wait. While held, new entries are still recorded in
history; warn and error entries bank ("N held back, click to resume") and the
rest are not shown. **Resume** eases the streams back up and, if the pause
lasted 5 s or more, starts a **catch-up**: a short timeline from the moment you
paused to now, replaying what arrived (same digest and pacing as 5.6, tagged
`REPLAY`). The clock shows it with the legend `CATCH-UP` and a countdown to
live (`LIVE IN 0:12`) next to the sweeping time and the segment strip, and the
banked warn/error entries are in the replay, not shown twice. A shorter pause
just replays the banked warn/error entries. Entries that arrive during the
catch-up bank and replay when it ends, as after any timeline. One key serves both modes: during a timeline
it pauses the replay, otherwise it pauses live. Starting a timeline or going
away clears a live pause (what banked stays banked). Held state is engine state
(ARCHITECTURE 12), so every client shows it.

### 5.3 Dismiss

- Distinct from Release. Freezes the Stream in place (same elapsed-preserving
  freeze), then runs the dismiss fade (§4.4) and removes it. This is the
  "I've seen this, make it go away" action, as opposed to Release's "let it
  keep drifting."

### 5.4 Presence (away/at-desk) & replay

- Two states: **at desk** (ambient mode — everything spawns and drifts
  normally) and **away** (banking mode — ambient spawning stops being shown;
  only entries judged worth surfacing, per whatever flagging logic is in
  use, are held in a queue instead).
- Returning to at-desk mode plays the banked queue back as a paced sequence
  of Replay-tagged Streams (§4.5), then resumes normal ambient behavior.
  Replay entries should feel *slightly* different in pace/treatment from
  live ones — not just tagged, but perceptibly a catch-up reel.
- In the current build, presence is a manual toggle. The intended real
  signal, once this is terminal/SSH-hosted, is session attachment: no active
  session attached = away; a session (re)connecting = at-desk and triggers
  replay. This is a cleaner proxy than any desk-presence heuristic and falls
  naturally out of hosting the app over SSH — worth preserving as the target
  design even though it isn't implemented yet.

### 5.5 Screensaver mode (browser, full screen, unattended)

*Status: built 2026-10-29; since P4 (2026-11-27) the same surface as the normal page: the control module, the
clock and the inspect view behave identically, and Escape first releases a catch, then folds the module, then
leaves.*

The screensaver is the browser surface (`?screensaver=1`) opened full screen
by an idle trigger (on ChromeOS, the extension in `extension/`). It is
**interactive**: you can catch, read, release and dismiss Streams as they pass
(§5.1-5.3) exactly as in the normal browser surface. Moving the mouse, typing,
or touching a Stream does **not** end it.

- **Leaving the screensaver:** an inward swipe that starts at any of the four
  screen edges. Detected with Pointer Events so touch, pen and mouse-drag all
  work: `pointerdown` within the edge zone, then travel inward past the
  threshold (§8) before release. Escape also leaves it, for keyboard-only use.
  A drag that starts inside the screen or travels along the edge does nothing.
- **A catch in progress is not interrupted** by the idle signal returning.
  Because the user is now active, the OS idle state flips to `active`; the
  extension must not treat that as "close". It closes the window only on the
  page's explicit dismiss message (sent on edge swipe or Escape) or when the
  screen locks.
- **Hit targets:** Streams are small and move; the clickable area should be the
  full lane height, not just the glyphs. Hovering a Stream highlights it
  (brightness only, no motion change); clicking catches it.
- **Releasing the display:** closing the window releases the keep-awake request.
- **Switching it off while you watch something:** the extension's toolbar button
  toggles `enabled` (grey `off` badge; a saver already up closes), and the
  options checkbox does the same and applies at once. While off, no idle event
  opens anything. A timed snooze is not built.
- **Invoking the timeline (§5.6) with no chrome on screen:** a faint
  `TIMELINE` toggle at the lower right (inboard of the exit-swipe zones, in
  right-thumb reach, opposite the clock) that expands into a column of window
  keys when tapped, and folds away after a choice or a few idle seconds. Same
  control in normal and screensaver mode. Pause and Live sit in the column while
  playing. (Revised 2026-10-30; it was a bottom-centre handle opening on approach.)
  *Its 1.35:1 contrast fails DESIGN 4.10; it is replaced by the control module
  (5.10) in P4.*

### 5.6 Timeline exploration (chronological playback)

*Status: built 2026-10-29 (engine, browser, screensaver handle, TUI); the window keys moved to the control module's TRANSPORT bank in P4 (2026-11-27).*

Away-replay (§5.4) answers "what did I miss since I left". Timeline
exploration generalizes it to "show me the last N, in order": the same
catch-up reel, but over a chosen window of history.

**Windows:** 5 min, 30 min, 1 h, 6 h, 12 h, 24 h, always ending now.

**Playback model.** A *virtual clock* sweeps from `now - window` to `now`
over a fixed playback duration (§8), not at wall-clock speed. Each stored
entry enters the screen when the virtual clock reaches the minute of its
original timestamp (an entry stamped 14:07:30 enters while the clock reads
14:07, positioned within that minute by its seconds). After entering, a Stream
lives and traverses at normal real-time speed (§4.2); only *entry times* are
compressed. All replay Streams carry the Replay treatment (§4.5).

**The clock.** *Restyled 2026-10-30 (4.7).* A playback module on the chassis
shows the virtual time at the playback head: a plate legend (`PLAYBACK`,
`TL-1`), a recessed display with an `HH:MM` readout in the viewer's local time
(replay color, glow), the window label (e.g. `-6H`, `+N` skipped), and a
60-segment strip that fills in discrete steps with a scale (`-6H` to `NOW`).
Three lamps show state: `RUN`, `HOLD` (blinks, with the digits, while paused)
and `AWAY` (the since-you-left replay). The display flickers for a few frames
when it engages. There are no eased animations. When a window crosses midnight
the readout adds a day prefix (`TUE 09:12`). It appears only during playback.
The clock **outlives the playback**: when it ends (or you tap Live) it stays,
frozen where it stopped, with `ENDED` and the `END` lamp, for as long as any
replayed stream is still crossing the screen, including the banked live entries
replayed on return. **Pause** holds every stream on screen: the engine freezes
their clocks, and the page eases them to a stop over about 0.8 s (and back up
over 0.5 s on resume) instead of freezing them dead. (2026-10-30.)
When the clock is ready to go (replays gone), it leaves with a **glitch**
instead of just vanishing: about half a second of stepped slices, sideways
jumps, an amber/cream colour split on the digits and brightness flashes, ending
in a collapse to a line. Reduced-motion users get a plain hide. It is cancelled
if a new playback starts.
The analog dial and smooth ring were dropped: a stepped counter fits the
hardware grammar better.

**Density.** Compression can put far more entries into a second than the
screen can hold (a 24 h window may contain thousands of entries in a few
minutes of playback). Playback is therefore a *digest*, not a transcript: a
per-second display budget is planned up front, one bucket per second of
playback, so the digest is fair across the whole window and not just within a
tick. Per bucket: errors are never dropped; the remaining room is split half to
*priority warns* and half to the general pool (either side takes what the other
cannot fill); every pool is shared round-robin across families (4.9) first and
then across the sources within each family, with the start rotated per bucket
so no family or source is always first. Only what the lens shows (5.11) is a
candidate at all. A message template that
repeats heavily across the window is *noisy* (a template is the source plus the
first two words with digits masked, and noisy means more than 2% of the window
and at least 20 repeats). Noisy warns lose the priority slot, and in the general
pool noisy entries go after calm ones except in one bucket of four, so a
representative sample of the noise stays visible. A rare warn, such as an
accepted login, always keeps priority.
(Measured on a real server: 24 h held ~10,400 entries, ~2,650 of them warns,
which is ~11 warns/s at 24 h playback speed against a screen that holds ~2
new Streams/s, so warns cannot all be shown either.) The clock label shows how
many entries a minute held beyond what was shown (`+37`). Full-fidelity
reading is explicitly out of scope; that is a log viewer, which ALM is not.

**Live data while playing.** Live ingest continues and is stored. While a
timeline plays, live entries are not shown; warn/error are banked exactly as
when away (§5.4) and the badge reads "N live since" (decided). On exit or completion ALM
returns to live and, if anything was banked, offers/plays it as an ordinary
away-replay.

**Controls.** Start a window, stop (back to live), pause/resume. Browser: window
the lower-right timeline toggle (4.7, 5.5). TUI: `t`
cycles live, 5m, 30m, 1h, 6h, 12h, 24h, live; `p` pauses; `x` returns to live. Catch,
release and dismiss work on replay Streams as on live ones; pausing the
timeline also holds the virtual clock.

**Relationship to away-replay.** Away-replay becomes the special case "window =
since I left". One mechanism, two entry points.

**Source of truth.** History needs a persistent store (see §9). The engine
owns playback state (§7.1); renderers receive an anchor (`virtual_start`,
`real_start`, `rate`) in a `playback` event and compute the clock locally,
consistent with §7.4. Spawn events during playback carry the original
timestamp so the detail view shows when the entry *happened*.

### 5.7 Desk events (who touched the machine)

*Status: built 2026-10-29.*

While the screensaver is up, interaction with it is itself worth knowing about
later. The screensaver page reports three kinds of event to the engine over the
existing WebSocket (`{action: "desk", kind, detail}`):

- `opened`: the saver came up (info).
- `input`: the first input after a quiet gap (default 30 s, `?deskquiet=` for
  tests), with how long it had been quiet and the input type, e.g.
  `input after 2.1h quiet (touch)` (warn). A freshly opened window's own
  synthetic pointer events (first 2 s) are ignored.
- `dismissed`: how it was left, e.g. `dismissed by edge swipe from right
  (touch)` or `dismissed by Escape` (warn).

**Where they appear, and where they do not.** They are recorded to history only
(source `desk`), so they show up in timeline playback (§5.6), where a rare
template keeps priority in the digest. They are never shown as live drops,
never reach the TUI, and do not trigger burst detection. The same events are
also written, in readable form, to the extension's activity log on its options
page. This is deliberate: a touch is something to read about after the fact, not
something to flash on a screen you may be looking at.

**Limits.** ALM can say that something touched the saver and when, not who.
The page only sees input while it is open; a sleeping device records nothing.

### 5.10 The control module (one instrument)

*Status: built 2026-11-27 (P4); the TAPE key followed with P8. The pairing card (P5) is not built. Mockup: `docs/mockups/module.html`.*

**The collapse.** The screen is glass and data. Everything you can operate
folds into one instrument at the lower right, **CM-1**. The header (brand,
live dot, filter pills, presence pill), the footer status line and the
timeline column all go. The nameplate already carries the brand; lamps carry
the state. Normal mode and screensaver mode become the same surface: only
the cursor hiding and the exit swipe (5.5) differ.

**Folded** (almost always): a small plate, about the size of today's
`TIMELINE` toggle, inboard of the exit-swipe zones.
- Legend `ALM-1`, then four lamps: `LINK` (steady when every collector
  streams, blinking amber while one retries, dark when down), `LIVE`,
  `HOLD` (blinks while anything is held), `AWAY`, and `TRACE` while a trace
  is on (5.11). A lit `TRACE` lamp shows the traced value and a `×`, and
  tapping it clears the trace; the other lamps only report.
- A two-digit counter window in amber: warn and error entries banked while
  held, away or playing ("N live since" today). It is the brighter cue E10
  asked for, and it reads from across a room.
- The plate is small, solid and drawn in chassis tones; lit lamps are the
  only bright parts. Its legends and unlit lamps still meet the legibility
  floor (4.10): an unlit lamp is a ring, not a dark dot. The plate is never
  dimmed with opacity.

**Unfolded** (on tap, click or `M`): the plate first extends to the module's
full width (about 170 ms), then the banks slide up out of it, the bottom bank
first (about 210 ms). Closing is the reverse: the banks slide down into the
plate, then it draws back to its folded width (decided 2026-11-27, replacing
the discrete steps of the first draft). Each bank has a legend on the
left and keys on the right. A key is a small rectangle with its legend and a
lamp. Active means the lamp is lit in chassis amber, never a key filled with a
data colour.

```
 TRANSPORT   [HOLD] [LIVE] [AWAY]   5M  30M  1H  6H  12H  24H   [TAPE]
 LENS        L1 ALL   L2 WATCH   L3 SECURITY   L4 QUIET        HIDDEN 12
             [sshd |||| (o) ALL M S] [ufw ||| (o) ALL M S] [CRON | (o) ERR M S] ...
 GLASS       G1 PHOSPHOR   G2 BLACKOUT   G3 GRATICULE   G4 IMAGE   DIM 1 2 3
 LINK        myserver  *  0.4 s        screen  desk
            [ALM-1  LINK  LIVE  HOLD  AWAY   03]
```

- **TRANSPORT** holds what the timeline column and the presence pill did:
  hold, back to live, away, the window keys, and later the tape (5.12).
- **LENS** picks a lens (5.11) and shows one channel strip per source seen
  in the last 24 hours: a meter, a floor rotary (ERR, WARN, ALL), mute and
  solo. `HIDDEN` counts warn and error entries muted off the glass.
- **GLASS** picks a glass and dim step (4.8).
- **LINK** lists each collector with a lamp and its lag, and this screen's
  name. A version mismatch shows here as a lamp and one line.

It folds after a choice, by the same motion reversed, on Escape and on a click
outside. By default it does not fold on a timer (6 s was far too quick, changed
2026-11-28): a setting on the extension's options page turns that on, with its
own delay (30 s, 3 to 600). Keys: Space hold, `L` next lens, `G` next glass, `T` next window,
`A` away, `M` open or fold, `K` acknowledge (5.13). The playback clock (5.6, TL-1) stays a separate
instrument at the lower left and appears only during playback.

**Pairing card.** Until a screen has received its first entry, the glass
shows one card in the centre instead of empty lanes: `ALM-1 NOT PAIRED`, the
single command to run on the collector, and three lamps that light as the
steps complete (`KEY`, `ENROLLED`, `STREAM`). When the first entry arrives
the card leaves with the clock's glitch and the rain begins. The first data
is a moment, not a page load.

**Intent.** A calm, finished object. The glass is for the data; the module is
the only thing your hand goes to, and it answers in lamps before words. Text
appears only when you ask for it (inspect, a bank's legends). This is the
design language at its plainest: built for a person, standing in front of a
machine feed.

### 5.11 Lenses (filtering the glass, not the record)

*Status: built 2026-11-27 (engine P3, the LENS bank and strips P4). Mockup:
`docs/mockups/module.html?lens=l3&open=1` and `?trace=1`.*

**The problem with filtering an ambient display.** Density is the signal
(2.3): a busy screen means a busy server. A filter that removes entries
makes the screen look calmer than the machine is. So a lens does not delete
what is below its floor; it turns it into a **ghost**: the same stream at
about 15% opacity, blurred, without its tag, not catchable. You can no
longer read it, but the shape of the traffic stays true. Removing a source
outright is a separate, deliberate act (mute).

**Channel strips.** The LENS bank of the module (5.10) is a small mixing
desk. Like a real console it has group strips: one per **family** (4.9) with
recent traffic, at most eight. Tapping a family's name folds its sources out
beside it as narrower strips (stepped, as the banks open); tapping again folds
them back. Each strip, family or source, has:
- a **meter**: entries per minute, segments stepping up, the top two in amber;
- a **floor** rotary with three detents, `ERR`, `WARN`, `ALL`: below the floor
  is a ghost;
- **M** (mute): the source leaves the glass entirely. Its warn and error
  entries are counted in `HIDDEN`;
- **S** (solo): while any strip is soloed, every other source is a ghost.
  Solo is for "show me only sshd for a minute" and is not saved in the lens.

**Lenses** are saved sets of floors and mutes, picked by code:

| Code | Name | Floors and mutes |
|---|---|---|
| L1 | ALL | everything at ALL (today's default) |
| L2 | WATCH | `*` WARN, `web` ALL |
| L3 | SECURITY | `security` ALL; `*` ERR; `jobs` muted |
| L4 | QUIET | `*` ERR; `jobs` muted |

Floors and mutes are set per family and may be overridden per source (a
family strip sets all its sources; touching a source strip makes it an
override, shown by a lit lamp on that strip).

**Trace (follow one thing).** From the inspect view of a caught entry, `TRACE`
follows its address (later its user or path) across every source: matching
streams get a cream underline and the value glows, everything else is
desaturated (never dimmed: 4.10), and the plate's `TRACE` lamp is lit, naming
the value; tapping it stops the trace. A traced
entry shows whatever the lens says, even from a muted source. Cream because tracing is
attention, the same channel as caught (4.5). `REPLAY ITS 24H` next to it starts
a playback of only that address, so "what has this one been doing?" is one
gesture. Trace needs structured fields on entries (PLAN 4).

Rules:
- A lens never touches the record. History, the collector and the burst
  detector see everything.
- **Quiet, never silent.** Muted warn and error entries are counted
  (`HIDDEN`). ALM's own entries (source `alm`: bursts, lost links) bypass the
  lens at every level: they cannot be muted or ghosted (decided 2026-11-27,
  `docs/spec/P3-prefs-lenses.md`).
- A lens change acts on what is already on the glass, not only on what comes
  next: newly ghosted streams drop to ghost in one step, muted ones take the
  dismiss fade (0.6 s). Turning a knob must change the glass within a second.
- One lens applies everywhere on the screen: live, catch-up, timeline and
  tape. A 24 h playback spends its digest budget on what passes the lens, and
  ghosts take no budget. Changing the lens during a playback replans the rest
  of it from the playback head.
- Lenses are engine state, shared by every client of the screen (7.3). You
  can edit your own; built-ins can be restored.

### 5.12 The tape (finding and replaying any moment)

*Status: built 2026-11-28 (P8). Engineering spec with every state, gesture and number:
`docs/spec/P8-tape.md`. Mockup: `docs/mockups/module.html?tape=1` (browsing) and `?play=1` (playing).*

The timeline (5.6) answers "the last N, ending now". The **tape** answers "show me that moment". It is the
whole record on the screen drawn as density over time, opened from `TAPE` in the module's TRANSPORT bank. It is
still not a log viewer: no table, no search box. The tape finds moments; the rain reads them.

**One instrument, two sizes.** The TL-1 clock is a small tape. Opening the tape grows the clock along the bottom
of the glass into **TP-1** (in steps); the lanes give up that strip. The module, sitting above it, drops its LINK
bank (the plate keeps the LINK lamp) and scrolls if still too tall. Closing it (`× CLOSE` at the right of
its head, `TAPE`, `Y` or Escape) sends it off with the clock's glitch (cut at once with reduced motion); a
playback goes on either way. While live, an open tape is for **browsing**: the rain stays live above it.

**What it shows.**
- **Tracks**: one per busy family (up to four, glyph at the left) and `OTHER`, so "the web went quiet while
  security spiked" reads as two shapes. Bars on a logarithmic scale; an amber tick where a slice held warns, an
  orange-red one for errors. Muted sources (5.11) are left out and counted (`MUTED nn`); ghosts count, because
  they are density on the glass too.
- **Landmarks** on a rail above the tracks: bursts (orange-red), silences (amber outline, 5.13), lost and
  restored links (short amber ticks), desk events (cream ticks under the baseline), rare errors (rare in the whole
  record).
- **The marks reel** (`MARKS`, P8d): every mark in the record except desk events, in time order, in one row of
  keys that slides as the window moves along the record. At the oldest end the first marks stand at the left, at
  now the newest stand flush right, and a short amber tick above and below the row shows where the window is; it
  moves one way only. Marks inside the window have a lit border and cream time (the others are never dimmed).
  Swipe the reel and the window follows; when the window is all of the record, only the reel scrolls. Pointing at
  the tracks never moves it. A lost link and its return are one mark with its length (`LINK myserver 4M`, or
  `DOWN`). Marks of one type within five minutes merge (`BURST x3`), bursts only for one address. While a
  playback is followed the reel steps as the head passes each mark. Pointing at a key lights its notch on the
  rail, and the reverse.
- **Gaps** (the collector was down) are hatched and labelled `NO DATA 1H05`; before the start of the record it
  reads `NOT RECORDED`. Absence must never look like calm. Plain quiet is an empty track, not a gap.
- **Zoom** in six steps: `7D`, `3D`, `24H`, `6H`, `1H`, `15M`.

**Reading it.** Pointing at the tape reads out the slice under the pointer in the counter box at its left: day
and time, entries, warns and errors, the top source. No floating tooltips; the readout is part of the hardware.

**Choosing a moment.** Tap the tape to cue a range around that point (its length follows the zoom: an hour at
`7D`, a minute at `15M`), drag across it to cue an exact span, drag the **IN** and **OUT** handles to adjust.
The cue line says what PLAY will do before you press it: `CUE 02:40 to 03:40 · 1H · 60X · ABOUT 60 S`. Tapping a
landmark plays the moment around it at once. `<< MARK` and `MARK >>` step through the reel's marks.

**Playing it.** PLAY sweeps the cue through the same digest and clock as 5.6. **Speed** `½`, `1`, `2` times the
usual pace (slower shows a fuller digest, faster a sparser one), or `1:1`, real time, for ranges of 30 minutes or
less, which shows everything the screen can hold. Tapping inside the playing range or dragging the head
**seeks**. The view follows the head by pages (a stepped jump when it nears the edge), never a smooth scroll;
panning away stops following until asked. The window keys stay as shortcuts: cue the last N and play.

**What the glass does during a playback.**
- The scanlines warm toward replay amber: the glass admits it is showing the record. Data colours do not change.
- In a full playback nothing on the glass is live, so the per-stream `REPLAY` badge is dropped; it stays wherever
  live and replayed streams mix (catch-up, away return, banked entries after a playback). A setting keeps it
  always.
- **What was left out is named, not just counted**: `NOT SHOWN +412` and its top sources
  (`ufw 361 · CRON 30 · caddy 21`).
- The horizontal axis of the glass is **not** a time axis during playback: entries enter by virtual time but
  cross at real speed. Time lives on the counter and the tape, never as a ruler on the glass.
- Live warn and error that arrive meanwhile bank into the module's counter as today; anything the annunciator
  latches (5.13) lights at once.

**Getting around it** (added during the build).
- **The whole record in one strip** under the tracks, with a **frame** showing what the tape shows. Drag the frame
  to move along the record; drag either edge to widen or narrow it to any span between the zoom steps; tap the
  strip outside it to jump there.
- **Go to** a date and time: `GO TO` (or `G`) opens a date-and-time field; going there centres the tape on that
  minute and cues around it, ready to PLAY. `N` returns the tape to now. At the live edge, zooming keeps now in
  view.
- **Fast-forward through quiet.** A playback does not sweep empty time: when nothing is due for the next couple
  of seconds and the glass has had a moment to settle, the head jumps to just before the next entry (or to the
  end). The clock says so (`FF +2H14` on TL-1, `Fast-forward 02:14 to 04:28` in the counter box) and the skipped
  stretch flashes on the tape. A key on the tape, `SKIP QUIET`, turns it off (a screen preference).

**With the rest.** A trace (5.11) draws the followed address's own density as a cream line over the tracks, and
`REPLAY ITS 24H` plays only its entries. Catch-up and the away return appear on the tape as their own ranges.
Everything works by touch in screensaver mode (handles and keys at least 32 px tall, the exit-swipe zones left
free), by keyboard everywhere, and without motion for reduced-motion users. All text meets 4.10.

### 5.13 The annunciator (what must not scroll away)

*Status: proposed 2026-11-25. Mockup: `docs/mockups/module.html?ann=1`.*

Rain is good at "a lot is happening" and bad at "this one thing happened and
you were not looking". Industrial panels solved this with the
**annunciator**: a row of labelled tiles that light on a condition, flash
until acknowledged, then stay steady until the condition clears. ALM gets
one, **ANN-1**, at the upper right, present only while a tile is lit.

- A tile has a legend (`BURST`, `SILENT`, `LINK`, `NEW KIND`), one line of
  detail and its time. **Flashing** means not yet acknowledged; **steady**
  means seen but still true. Tap the tile (or `K`) to acknowledge; it clears
  itself when the condition ends.
- Which conditions latch is a small, explicit list, not a judgment made by the
  page: burst alerts, a link down longer than a few minutes, an **expected
  source gone silent** (below), and later whatever the flagging model of
  DESIGN 1 decides matters.
- **Silence is not calm.** Each source learns its normal rate by hour of day.
  When a source that is usually busy goes quiet (the web server stopped
  logging) or a periodic event fails to arrive (the nightly backup did not
  run), that is a `SILENT` tile. This is the one condition rain can never
  show, because there is nothing to draw.
- Acknowledgement is per screen and is recorded to history as a desk event,
  so the tape shows when someone saw it.
- Tiles use level colours because they report data conditions (`BURST` is an
  error, `SILENT` a warn). They are the only furniture allowed to flash.

---

## 6. Concurrency: lane overlap & highlighted refresh

Lanes are **not** a strict one-at-a-time queue. A lane becomes eligible for a
new arrival once its current occupant has progressed through roughly
**70–75% of its lifetime** — i.e., once it's substantially through being
read/displayed and is in (or near) its exit fade. The new arrival is drawn on
top (in front, in stacking order) of the still-finishing original and gets a
brief "fresh" highlight (§4.5) so the handoff reads as an intentional new
arrival cutting across the old one's tail, not a glitch. This keeps
throughput high without waiting for empty slots, and it's a deliberate,
literal expression of "new data arriving over old" rather than something to
avoid.

---

## 7. System architecture pattern

This pattern is what let the terminal and web surfaces genuinely share state
rather than run two parallel simulations that happen to look similar. Anyone
rebuilding this — in any stack — should preserve this separation.

### 7.1 Engine as sole authority

One module/process owns:
- The list of live Streams and their full state (content, timestamps,
  spawn/duration timing, caught/dismissed status, presence mode, filter,
  banked queue).
- All *mutating* logic: spawning new entries, catching, releasing,
  dismissing, toggling presence, replaying the banked queue.
- A publish/subscribe mechanism: any number of listeners (a terminal
  renderer, any number of browser tabs) can subscribe to a live feed of
  every state change, from *any* origin.

No renderer ever mutates Stream state directly. Every renderer, regardless of
medium, calls the same small set of engine actions (`catch`, `release`,
`dismiss`, `togglePresence`, `setFilter`) — this symmetry is what guarantees
a catch performed in one surface is immediately visible and correctly
frozen in every other surface, because there's only one Stream object, not
one per renderer.

### 7.2 Thin, symmetric renderers

Each renderer's job is exactly two things:
1. Turn current engine state into its medium's rendering primitives
   (character cells with color for a terminal; DOM/CSS motion for a browser;
   whatever else for whatever else).
2. Turn user input (clicks, keys, taps) into calls on the engine's action
   methods.

A renderer should contain **no** log-lifecycle logic of its own — no local
"is this expired yet," no local severity banking. If a renderer starts
accumulating that kind of logic, it's drifting from thin-client status and
will eventually desync from the other surfaces.

### 7.3 What's shared vs. what's local

**Shared (engine-owned):** content, timestamps, spawn time, duration,
severity, caught/dismissed status, presence, filter, banked queue.

**Local (per-renderer only):** lane/row assignment. Different surfaces have
different, incompatible geometries (terminal rows vs. browser viewport
height), so forcing a single shared "lane number" across mismatched spaces is
fragile and pointless. Instead, each renderer independently runs the *same
algorithm* (pick a free lane, honoring the overlap-eligibility rule in §6)
against its own geometry, the first time it becomes aware of a given Stream.
Two renderers may legitimately put the same Stream in different visual rows
— that's fine and expected.

### 7.4 Event model: discrete lifecycle events, not position ticks

The engine broadcasts discrete events — *spawned*, *caught*, *released*,
*dismissed*, *exited*, *presence changed*, *filter changed* — each carrying
enough information (duration, elapsed-at-event-time, content) for a receiving
renderer to compute the Stream's position/animation state locally and
continuously from then on. The engine does **not** broadcast a position on
every tick. This keeps the event stream cheap regardless of how many Streams
are active, and keeps each renderer's motion smooth and locally owned rather
than jittering with network/update timing.

*Addition (timeline, §5.6):* a `playback` event carries
`{window_s, virtual_start, real_start, rate, paused, state}`; the `snapshot`
includes the current playback state so a client that connects mid-playback
shows the clock at the right place. The clock is derived locally from that
anchor, never ticked from the server. A 1 Hz `playback_stats` event carries
the skipped-entry counter; it is a counter, not a position.

### 7.5 Pause/resume semantics, precisely

Because catch/release must preserve elapsed progress (§5.2), and because
different renderers may not share a clock, the cleanest implementation is:
track *elapsed time*, not *absolute position*, as the thing that freezes.
When catching, record the elapsed duration at that instant. When releasing,
reconstruct an effective start time as "now minus that recorded elapsed
duration." Every renderer computing position from `(elapsed, duration)`
rather than from a server-pushed coordinate stays correct through pause and
resume without any special-casing.

---

## 8. Calibrated parameters (starting points, not gospel)

These are the values the reference build converged on — reasonable starting
points for a rebuild, worth re-tuning by eye rather than treating as exact:

| Parameter | Value | Notes |
|---|---|---|
| Lane overlap threshold | ~72% of lifetime | When a lane becomes eligible for a new arrival |
| Dismiss fade duration | ~0.6s | Freeze-then-fade window |
| Fresh-highlight duration | ~0.4–0.7s | Brightness pulse on spawn/overlap |
| Edge fade zone | ~12–17% of lane width, each side | Ambient entrance/exit dissolve |
| Reveal window width | fixed character/pixel budget, tuned to taste | Should *not* scale with message length |
| Reveal completion | ~90–95% of lifetime | Marquee should nearly finish, not freeze early |
| Entry lifetime | scales mildly with message length, capped | Longer messages get a bit more time, not unboundedly |
| Replay pacing | ~15% slower than live | Perceptible as "catching up," not live |
| Timeline windows | 5m, 30m, 1h, 6h, 12h, 24h | Always end at now |
| Timeline playback duration | 30s, 60s, 90s, 150s, 180s, 240s for the windows above | Starting guess; tune by eye. 24h plays ~360x |
| Timeline display budget | ~1.5 Streams/sec | Lane count and lifetime cap what the screen can hold |
| Screensaver edge zone | 24 px from each screen edge | Where an exit swipe may start |
| Screensaver swipe threshold | 64 px inward | Travel needed to count as a swipe |
| Vignette darkness | <= ~25% at corners, beneath text | See §4.6 |
| History retention | 7 days | `--keep-days` |
| First-run journal window | 24 h | `--backfill HOURS`, 0 = from now; later runs resume by cursor |

---

## 9. Deferred work / open questions

- **Real flagging logic.** Currently: a hardcoded severity check
  (warn/error banked while away). The eventual local-model-based "does this
  matter" judgment should be swappable in without changing anything about
  the presence/replay interaction contract above.
- **Real presence detection.** Currently a manual toggle. Target: derive it
  from session attachment (see §5.4) once hosted over SSH; would need a
  clean hook for "a session just attached/detached" wherever this is
  eventually deployed.
- **Real log ingestion.** Currently mock/generated data. Wiring in an actual
  source (system journal, `tail -f`, structured log stream, etc.) is a
  content-layer concern and shouldn't require changes to anything in §5–§8.
- **Caught-on-connect edge case.** If a new client (e.g., a browser tab)
  connects while some other surface currently has a Stream caught, that
  client should render it as already-caught/frozen from the start, not miss
  it. Worth an explicit test case in any rebuild.
- **History store (§5.6), built.** SQLite in the data directory, one row per entry
  with an epoch timestamp, written before display sampling so playback has the
  evidence, pruned to a retention (default 7 days, configurable). This also
  lets the away bank survive restarts.
- **Sync.** The record lives on the watched host. Each follower stores a cursor
  (journal cursor, or last epoch for files) with the entries and resumes from it
  on every start and reconnect; a collector on the host (`alm_collector.py`) can
  keep the record itself and stream it by cursor. Synced entries (older than 60 s
  on arrival) go to history only and do not run the burst detector, so the
  collector raises the alerts. `--backfill` is only the first-run window.
- **Timeline scrubbing and speed control** are built as the tape (5.12). Backfill does not
  run the burst detector, so scans from before a restart show as individual
  warns/blocks, not as a single burst alert.
- **Mouse/input portability caveats.** Terminal mouse reporting is a
  standard protocol but can be silently swallowed by terminal multiplexers
  (tmux/screen) unless explicitly enabled — worth a note in onboarding docs
  for whichever rebuild inherits this.

---

## 10. Platform notes (context from exploration, not requirements)

- The built-in ChromeOS screensaver slot was set aside (it offers only Google
  Photos / art, and no hook for third-party content was found), and an OS
  screensaver assumes the page can be frozen while idle, which fights a tool
  that must keep ingesting. What was built instead (2026-10) is a Chrome
  extension (`extension/`) that opens ALM full screen on `chrome.idle` and
  holds the display awake with `chrome.power`. Ingestion does not depend on
  the screensaver: the engine runs independently of the browser window.
- The terminal surface is intended to be a plain program accessed *over*
  SSH, not an SSH-aware program itself — it should not embed or manage any
  SSH server logic; it just needs to render and accept input correctly in a
  standard remote terminal session.

---

## 11. Reference implementation (context only)

A working instantiation of this spec exists: Python + Textual for the
terminal renderer, FastAPI + WebSocket for the web renderer and transport,
both as thin clients over a shared headless engine object, run together from
one process/event loop. This is provided as a working proof that the pattern
in §7 holds up in practice — including a resolved instance of the exact
pitfall described in §4.2 — not as a constraint on how a rebuild should be
done. Any stack capable of (a) owning shared mutable state with a pub/sub
layer and (b) rendering to at least one of "a character grid" or "a DOM" can
implement this spec faithfully.
