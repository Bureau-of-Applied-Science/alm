"""Lenses: what of the record reaches the glass, per screen (DESIGN 5.11, docs/spec/P3-prefs-lenses.md).

A lens sets a **floor** per family or source: an entry at or above its floor reads in full (`show`), one below it
is a **ghost** (shape without words). A **muted** family or source leaves the glass (`hide`) and its warn and
error entries are counted. **Solo** (engine state, never saved in a lens) ghosts everything outside its keys for
a moment. **Trace** (engine state) shows everything carrying one value of one field, whatever the lens says.

Pure logic, standard library only. A lens never touches the record: history, the collector and the burst
detector see every entry.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Iterable, Mapping, Optional

from alm.entry import FAMILIES

FLOORS = ("err", "warn", "all")             # what reads in full; below the floor is a ghost
CODES = tuple(f"L{i}" for i in range(1, 10))
MAX_NAME = 11
MAX_KEYS = 64
MAX_SOURCE = 64
ALWAYS = ("alm", "desk")                    # ALM's own entries and the record of the desk: never filtered

_PASSES = {"err": {"error"}, "warn": {"warn", "error"}, "all": {"debug", "info", "warn", "error"}}


class LensError(ValueError):
    """A lens definition that cannot be used; the message names the problem."""


@dataclass(frozen=True)
class Lens:
    code: str                                # "L1".."L9"; built-ins are L1-L4
    name: str                                # shown on the key (uppercase there); 1-11 characters
    floors: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))   # key -> floor
    mute: frozenset = frozenset()            # keys
    builtin: bool = False

    def floor(self, source: str, family: str) -> str:
        """Resolution: the source's own floor, else its family's, else `*`, else `all`."""
        f = self.floors
        return f.get("source:" + source) or f.get("family:" + family) or f.get("*") or "all"

    def muted(self, source: str, family: str) -> bool:
        return ("source:" + source) in self.mute or ("family:" + family) in self.mute

    def to_json(self) -> dict:
        return {"code": self.code, "name": self.name, "floors": dict(sorted(self.floors.items())),
                "mute": sorted(self.mute), "builtin": self.builtin}

    def same_rules(self, other: "Lens") -> bool:
        return dict(self.floors) == dict(other.floors) and self.mute == other.mute and self.name == other.name


def _lens(code: str, name: str, floors: dict, mute: Iterable[str] = (), builtin: bool = True) -> Lens:
    return Lens(code, name, MappingProxyType(dict(floors)), frozenset(mute), builtin)


BUILT_INS: tuple[Lens, ...] = (
    _lens("L1", "ALL", {"*": "all"}),
    _lens("L2", "WATCH", {"*": "warn", "family:web": "all"}),
    _lens("L3", "SECURITY", {"*": "err", "family:security": "all"}, {"family:jobs"}),
    _lens("L4", "QUIET", {"*": "err"}, {"family:jobs"}),
)
SHIPPED = {l.code: l for l in BUILT_INS}
BUILT_IN_LENSES = tuple(l.to_json() for l in BUILT_INS)      # the `lenses` preference's default


def key_problem(key) -> Optional[str]:
    """Why `key` is not a lens key (`*`, `family:<one of the eight>`, `source:<name>`), or None."""
    if key == "*":
        return None
    if not isinstance(key, str) or ":" not in key:
        return f"key {key!r} is not '*', 'family:<name>' or 'source:<name>'"
    kind, _, name = key.partition(":")
    if kind == "family":
        return None if name in FAMILIES else f"family {name!r} is not one of {', '.join(FAMILIES)}"
    if kind == "source":
        if not name or len(name) > MAX_SOURCE or any(c.isspace() for c in name):
            return f"source {name!r} must be 1-{MAX_SOURCE} characters without spaces"
        return None
    return f"key {key!r} is not '*', 'family:<name>' or 'source:<name>'"


def from_json(d, builtin: Optional[bool] = None) -> Lens:
    """A Lens from its stored form, validated; raises LensError."""
    if not isinstance(d, dict):
        raise LensError("a lens is an object with code, name, floors and mute")
    code, name = d.get("code"), d.get("name")
    if code not in CODES:
        raise LensError(f"code {code!r} is not one of L1-L9")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME:
        raise LensError(f"{code}: name must be 1-{MAX_NAME} characters")
    floors, mute = d.get("floors", {}), d.get("mute", [])
    if not isinstance(floors, dict) or not isinstance(mute, (list, tuple, set, frozenset)):
        raise LensError(f"{code}: floors is an object and mute a list")
    if len(floors) + len(mute) > MAX_KEYS:
        raise LensError(f"{code}: at most {MAX_KEYS} keys")
    for k, v in floors.items():
        if key_problem(k):
            raise LensError(f"{code}: {key_problem(k)}")
        if v not in FLOORS:
            raise LensError(f"{code}: floor {v!r} for {k} is not one of {', '.join(FLOORS)}")
    for k in mute:
        if k == "*" or key_problem(k):
            raise LensError(f"{code}: cannot mute {k!r}" + (f" ({key_problem(k)})" if k != "*" else ""))
    return _lens(code, name.strip(), floors, mute, code in SHIPPED if builtin is None else builtin)


def validate(value, current: Iterable[Lens] = ()) -> list[Lens]:
    """The `lenses` preference: a list of lens objects, codes unique. Built-in codes cannot be redefined: each must
    match its shipped definition or the one the screen already holds (kept from an older release until restored,
    `lens_restore`). Missing built-ins are added back. Returns the lenses in code order; raises LensError."""
    if not isinstance(value, (list, tuple)):
        raise LensError("lenses is a list")
    held = {l.code: l for l in current}
    out: dict[str, Lens] = {}
    for d in value:
        lens = from_json(d)
        if lens.code in out:
            raise LensError(f"{lens.code} is defined twice")
        if lens.builtin:
            ok = [l for l in (SHIPPED[lens.code], held.get(lens.code)) if l is not None and l.same_rules(lens)]
            if not ok:
                raise LensError(f"{lens.code} is built in and cannot be redefined (copy it to L5-L9)")
        out[lens.code] = lens
    for code, lens in SHIPPED.items():
        out.setdefault(code, lens)
    return [out[c] for c in sorted(out)]


def free_code(lenses: Iterable[Lens]) -> Optional[str]:
    used = {l.code for l in lenses}
    return next((c for c in CODES if c not in used), None)


def traced(fields: Mapping, trace: Optional[tuple[str, str]]) -> bool:
    if not trace:
        return False
    v = fields.get(trace[0]) if fields else None
    return v is not None and str(v) == trace[1]


def solo_matches(source: str, family: str, solo) -> bool:
    return ("source:" + source) in solo or ("family:" + family) in solo


def verdict(entry, lens: Lens, solo=frozenset(), trace: Optional[tuple[str, str]] = None) -> str:
    """"show", "ghost" or "hide" for anything with level, source, family and fields (an Entry, a history Row).

    In order: ALM's own entries (and desk events, which only ever arrive through history) show; a traced entry
    shows (trace overrides floors, solo and mute); muted hides; while solo is active, anything outside it is a
    ghost; then the floor decides."""
    source, family = entry.source, entry.family or "app"
    if source in ALWAYS:
        return "show"
    if traced(entry.fields, trace):
        return "show"
    if lens.muted(source, family):
        return "hide"
    if solo and not solo_matches(source, family, solo):
        return "ghost"
    return "show" if entry.level in _PASSES[lens.floor(source, family)] else "ghost"
