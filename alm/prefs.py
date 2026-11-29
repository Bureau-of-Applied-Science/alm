"""Screen preferences (docs/spec/P3-prefs-lenses.md section 1). One table describes every preference; validation,
storage, the protocol and `docs/prefs.md` (written by `tools/prefs_doc.py`) all read it.

Preferences belong to the screen, not to a viewer: the engine owns them and every client sees the same values
(DESIGN 7.3). They are stored as JSON in the screen's history database (table `prefs`); without a history they
live in memory for the run.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Mapping

from alm import lenses as L

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pref:
    key: str
    kind: str                 # "choice" | "int" | "bool" | "lenses"
    default: object
    choices: tuple = ()       # for "choice" (empty for `lens`: its choices are the codes in `lenses`)
    bounds: tuple = ()        # (lo, hi) for "int"
    doc: str = ""             # one line, for docs/prefs.md


PREFS: dict[str, Pref] = {p.key: p for p in (
    Pref("glass", "choice", "g1", ("g1", "g2", "g3", "g4"), doc="Background of the display (DESIGN 4.8)."),
    Pref("dim", "int", 1, bounds=(1, 3), doc="Whole-display dimmer: 1 full, 2 about 70%, 3 about 45%."),
    Pref("lens", "choice", "L1", doc="The active lens, by code; one of the codes in `lenses` (DESIGN 5.11)."),
    Pref("lenses", "lenses", list(L.BUILT_IN_LENSES), doc="Lens definitions: the built-ins L1-L4 plus your own, L5-L9."),
    Pref("replay_badge", "choice", "mixed", ("mixed", "always"),
         doc="REPLAY tag on replayed streams: only where live and replayed share the glass, or always."),
    Pref("module_autofold", "bool", False, doc="The control module folds itself after `module_fold_s` without input."),
    Pref("module_fold_s", "int", 30, bounds=(3, 600),
         doc="Seconds without input before the control module folds itself, when `module_autofold` is on."),
    Pref("skip_quiet", "bool", True,
         doc="Playback fast-forwards through stretches with nothing to show, the clock showing the jump (P8)."),
)}


def defaults() -> dict:
    return {k: json.loads(json.dumps(p.default)) for k, p in PREFS.items()}


def normalize(key: str, value, prefs: Mapping) -> object:
    """`value` checked against the table and returned in stored form; raises ValueError. `prefs` is the current
    map (the `lens` choice depends on `lenses`; `lenses` keeps built-ins the screen already holds)."""
    p = PREFS.get(key)
    if p is None:
        raise ValueError(f"no preference {key!r}")
    if p.kind == "choice":
        choices = p.choices or tuple(d["code"] for d in prefs.get("lenses", p.default))
        if value not in choices:
            raise ValueError(f"{key} must be one of {', '.join(choices)}")
        return value
    if p.kind == "int":
        if not isinstance(value, int) or isinstance(value, bool) or not p.bounds[0] <= value <= p.bounds[1]:
            raise ValueError(f"{key} must be a whole number from {p.bounds[0]} to {p.bounds[1]}")
        return value
    if p.kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if p.kind == "lenses":
        held = _lenses_lenient(prefs.get("lenses", ()))
        return [l.to_json() for l in L.validate(value, current=held)]
    raise ValueError(f"{key}: unknown kind {p.kind}")


def _lenses_lenient(value) -> list:
    out = []
    for d in value if isinstance(value, (list, tuple)) else ():
        try:
            out.append(L.from_json(d))
        except L.LensError:
            pass
    return out


def load(stored: Mapping[str, str]) -> dict:
    """The preference map from stored JSON strings: defaults, then each stored value that still validates.
    Unknown keys and values that no longer validate are ignored and logged once."""
    prefs = defaults()
    if "lenses" in stored:            # first, so `lens` validates against the stored lenses; built-ins it holds stay
        try:
            raw = json.loads(stored["lenses"])
            prefs["lenses"] = [l.to_json() for l in L.validate(raw, current=_lenses_lenient(raw))]
        except (ValueError, TypeError) as ex:
            log.warning("preference lenses ignored: %s", ex)
    for key, text in stored.items():
        if key == "lenses":
            continue
        if key not in PREFS:
            log.warning("unknown preference %r ignored", key)
            continue
        try:
            prefs[key] = normalize(key, json.loads(text), prefs)
        except (ValueError, TypeError) as ex:
            log.warning("preference %s ignored: %s", key, ex)
    return prefs


def doc_markdown() -> str:
    """docs/prefs.md, generated from the table (tools/prefs_doc.py writes it; a test keeps it in sync)."""
    lines = ["# Preferences", "",
             "Generated from `alm/prefs.py` by `tools/prefs_doc.py`; do not edit by hand.", "",
             "Preferences belong to the screen: the engine owns them and every client of the screen sees the same",
             "values. They are stored in the screen's history database (table `prefs`, JSON values) and changed with",
             "the WebSocket action `set_pref{key, value}` (ARCHITECTURE 6).", "",
             "| Key | Type | Default | Choices | What it does |", "|---|---|---|---|---|"]
    for p in PREFS.values():
        if p.kind == "lenses":
            default = ", ".join(f"{d['code']} {d['name']}" for d in p.default)
        else:
            default = f"`{json.dumps(p.default)}`"
        if p.kind == "choice":
            choices = ", ".join(f"`{c}`" for c in p.choices) if p.choices else "a code in `lenses`"
        elif p.kind == "int":
            choices = f"{p.bounds[0]} to {p.bounds[1]}"
        elif p.kind == "lenses":
            choices = "see DESIGN 5.11 and `alm/lenses.py`"
        else:
            choices = "true, false"
        lines.append(f"| `{p.key}` | {p.kind} | {default} | {choices} | {p.doc} |")
    return "\n".join(lines) + "\n"
