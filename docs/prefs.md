# Preferences

Generated from `alm/prefs.py` by `tools/prefs_doc.py`; do not edit by hand.

Preferences belong to the screen: the engine owns them and every client of the screen sees the same
values. They are stored in the screen's history database (table `prefs`, JSON values) and changed with
the WebSocket action `set_pref{key, value}` (ARCHITECTURE 6).

| Key | Type | Default | Choices | What it does |
|---|---|---|---|---|
| `glass` | choice | `"g1"` | `g1`, `g2`, `g3`, `g4` | Background of the display (DESIGN 4.8). |
| `dim` | int | `1` | 1 to 3 | Whole-display dimmer: 1 full, 2 about 70%, 3 about 45%. |
| `lens` | choice | `"L1"` | a code in `lenses` | The active lens, by code; one of the codes in `lenses` (DESIGN 5.11). |
| `lenses` | lenses | L1 ALL, L2 WATCH, L3 SECURITY, L4 QUIET | see DESIGN 5.11 and `alm/lenses.py` | Lens definitions: the built-ins L1-L4 plus your own, L5-L9. |
| `replay_badge` | choice | `"mixed"` | `mixed`, `always` | REPLAY tag on replayed streams: only where live and replayed share the glass, or always. |
| `module_autofold` | bool | `false` | true, false | The control module folds itself after `module_fold_s` without input. |
| `module_fold_s` | int | `30` | 3 to 600 | Seconds without input before the control module folds itself, when `module_autofold` is on. |
| `skip_quiet` | bool | `true` | true, false | Playback fast-forwards through stretches with nothing to show, the clock showing the jump (P8). |
