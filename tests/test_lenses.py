"""Lenses: definitions, validation, resolution and the verdict (docs/spec/P3-prefs-lenses.md sections 2 and 3)."""
import pytest

from alm.entry import EMPTY, FAMILIES, LEVELS, Entry, facts
from alm.lenses import (BUILT_IN_LENSES, BUILT_INS, SHIPPED, Lens, LensError, from_json, free_code, validate,
                        verdict)

L1, L2, L3, L4 = BUILT_INS


def e(level, source="s", family="app", **fields):
    return Entry(level, source, "m", None, family=family, fields=facts(**fields) if fields else EMPTY)


def lens(floors=None, mute=(), code="L5", name="MINE"):
    return from_json({"code": code, "name": name, "floors": floors or {}, "mute": list(mute)})


# ---- the verdict, rule by rule, in order ----------------------------------------------------------------------
def test_rule_1_alm_and_desk_always_show_even_muted_or_soloed_away():
    hard = lens({"*": "err", "source:alm": "err"}, ["family:app", "family:system"])
    for level in LEVELS:
        assert verdict(e(level, "alm"), hard, solo={"family:web"}) == "show"
        assert verdict(e(level, "desk", "system"), hard, solo={"family:web"}) == "show"


def test_rule_3_trace_overrides_mute_solo_and_floor():
    hard = lens({"*": "err"}, ["family:security"])
    x = e("debug", "sshd", "security", ip="198.51.100.7")
    assert verdict(x, hard) == "hide"
    assert verdict(x, hard, trace=("ip", "198.51.100.7")) == "show"
    assert verdict(x, hard, solo={"family:web"}, trace=("ip", "198.51.100.7")) == "show"
    assert verdict(x, hard, trace=("ip", "198.51.100.8")) == "hide"
    assert verdict(e("info", "x", "web", status=500), lens({"*": "err"}), trace=("status", "500")) == "show"


def test_rule_4_mute_beats_solo_and_floor():
    m = lens({"*": "all"}, ["source:CRON"])
    assert verdict(e("error", "CRON", "jobs"), m) == "hide"
    assert verdict(e("error", "CRON", "jobs"), m, solo={"source:CRON"}) == "hide"
    assert verdict(e("error", "anacron", "jobs"), m) == "show"                # a source mute is that source only


def test_rule_5_solo_ghosts_everything_outside_it_whatever_the_floor():
    assert verdict(e("error", "caddy", "web"), L1, solo={"family:security"}) == "ghost"
    assert verdict(e("debug", "sshd", "security"), L1, solo={"family:security"}) == "show"
    assert verdict(e("info", "sshd", "security"), L1, solo={"source:sshd"}) == "show"
    assert verdict(e("info", "ufw", "security"), L1, solo={"source:sshd"}) == "ghost"
    assert verdict(e("info", "sshd", "security"), L4, solo={"source:sshd"}) == "ghost"   # solo still respects floors


@pytest.mark.parametrize("floor,passes", [("err", {"error"}), ("warn", {"warn", "error"}), ("all", set(LEVELS))])
def test_rule_6_floors(floor, passes):
    for level in LEVELS:
        assert verdict(e(level), lens({"*": floor})) == ("show" if level in passes else "ghost")


# ---- resolution -----------------------------------------------------------------------------------------------
def test_resolution_source_then_family_then_star_then_all():
    l = lens({"*": "err", "family:web": "warn", "source:caddy": "all"})
    assert l.floor("caddy", "web") == "all"
    assert l.floor("nginx", "web") == "warn"
    assert l.floor("sshd", "security") == "err"
    assert lens({}).floor("x", "app") == "all"                                  # no `*`: everything reads
    assert lens({"family:web": "err"}).floor("x", "app") == "all"


def test_a_source_named_like_a_family_is_never_ambiguous():
    l = lens({"source:web": "err"})
    assert l.floor("web", "app") == "err" and l.floor("caddy", "web") == "all"


# ---- every built-in over the grid of families, sources and levels ---------------------------------------------
EXPECTED = {
    # code: (floor by family, muted families)
    "L1": ({f: "all" for f in FAMILIES}, set()),
    "L2": ({**{f: "warn" for f in FAMILIES}, "web": "all"}, set()),
    "L3": ({**{f: "err" for f in FAMILIES}, "security": "all"}, {"jobs"}),
    "L4": ({f: "err" for f in FAMILIES}, {"jobs"}),
}
PASS = {"err": {"error"}, "warn": {"warn", "error"}, "all": set(LEVELS)}


@pytest.mark.parametrize("built", BUILT_INS, ids=lambda l: l.code)
def test_every_built_in_over_the_grid(built):
    floors, muted = EXPECTED[built.code]
    for family in FAMILIES:
        for source in ("sshd", "caddy", "CRON", "postfix/smtpd", "kernel"):
            for level in LEVELS:
                want = "hide" if family in muted else ("show" if level in PASS[floors[family]] else "ghost")
                assert verdict(e(level, source, family), built) == want, (built.code, family, source, level)


def test_built_ins_as_designed():
    assert [(l.code, l.name) for l in BUILT_INS] == [("L1", "ALL"), ("L2", "WATCH"), ("L3", "SECURITY"), ("L4", "QUIET")]
    assert all(l.builtin for l in BUILT_INS)
    assert [from_json(d) for d in BUILT_IN_LENSES] == list(BUILT_INS)          # the stored form round-trips


# ---- validation -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad,problem", [
    ({"code": "L0", "name": "X"}, "L1-L9"),
    ({"code": "L10", "name": "X"}, "L1-L9"),
    ({"code": "L5", "name": ""}, "name"),
    ({"code": "L5", "name": "TWELVE CHARS"}, "name"),
    ({"code": "L5", "name": "X", "floors": {"family:weather": "all"}}, "weather"),
    ({"code": "L5", "name": "X", "floors": {"host:a": "all"}}, "host:a"),
    ({"code": "L5", "name": "X", "floors": {"source:": "all"}}, "source"),
    ({"code": "L5", "name": "X", "floors": {"source:a b": "all"}}, "spaces"),
    ({"code": "L5", "name": "X", "floors": {"*": "info"}}, "floor"),
    ({"code": "L5", "name": "X", "mute": ["*"]}, "mute"),
    ({"code": "L5", "name": "X", "mute": ["family:nope"]}, "nope"),
    ({"code": "L5", "name": "X", "floors": {f"source:s{i}": "all" for i in range(65)}}, "64"),
    ({"code": "L5", "name": "X", "floors": []}, "object"),
    ("L5", "object"),
])
def test_validation_names_the_problem(bad, problem):
    with pytest.raises(LensError, match=problem):
        from_json(bad)


def test_validate_the_preference():
    mine = {"code": "L5", "name": "MAIL", "floors": {"*": "err", "family:mail": "all"}, "mute": []}
    got = validate([mine])
    assert [l.code for l in got] == ["L1", "L2", "L3", "L4", "L5"]             # built-ins come back if left out
    with pytest.raises(LensError, match="twice"):
        validate([mine, mine])
    changed = dict(BUILT_IN_LENSES[2], floors={"*": "all"})
    with pytest.raises(LensError, match="built in"):
        validate([changed])
    with pytest.raises(LensError, match="list"):
        validate({"L5": mine})
    assert validate(list(BUILT_IN_LENSES)) == list(BUILT_INS)


def test_an_older_built_in_the_screen_holds_is_kept_until_restored():
    old_l2 = Lens("L2", "WATCH", {"*": "warn"}, frozenset(), True)            # as an earlier release shipped it
    stored = [dict(BUILT_IN_LENSES[0]), old_l2.to_json()]
    assert validate(stored, current=[old_l2])[1].same_rules(old_l2)
    with pytest.raises(LensError):
        validate(stored)                                                       # not held: it is a redefinition
    assert SHIPPED["L2"].floors["family:web"] == "all"


def test_free_code():
    assert free_code(BUILT_INS) == "L5"
    assert free_code(list(BUILT_INS) + [lens(code="L5"), lens(code="L7")]) == "L6"
    assert free_code([lens(code=f"L{i}") for i in range(1, 10)]) is None
