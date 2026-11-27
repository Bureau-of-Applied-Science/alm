"""The parsers against the corpus captured before the feed refactor (docs/spec/P2a-feed-contract.md): every
corpus line must become exactly the entry it became then. Regenerating the expectations is a behaviour change
and needs its own commit that says so (tools/characterize.py)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import characterize  # noqa: E402


@pytest.mark.parametrize("runner", sorted(characterize.RUNNERS))
def test_corpus_matches_what_the_parsers_made_before(runner):
    corpus = characterize.CORPUS / characterize.RUNNERS[runner][0]
    lines = characterize.read_lines(corpus)
    expected = [json.loads(l) for l in characterize.expected_path(runner).read_text().splitlines()]
    got = [json.loads(json.dumps(r, sort_keys=True, ensure_ascii=False)) for r in characterize.run(runner, lines)]
    assert len(got) == len(expected)
    for g, e in zip(got, expected):
        assert g == e, f"{runner} line {e['n']}: {lines[e['n']][:200]}"


def test_corpus_uses_documentation_addresses_except_the_burst_target():
    import ipaddress
    import re
    allowed = {"45.33.32.156", "2600:3c01::f03c:91ff:fe18:bb2f"}       # scanme.nmap.org, needed: bursts ignore non-global
    for f in characterize.CORPUS.glob("*.*"):
        for tok in re.findall(r"(?<![\w/.])[0-9a-fA-F:.]{7,}", f.read_text()):      # not version numbers (Chrome/120.0.0.0)
            tok = tok.strip(".:")
            try:
                a = ipaddress.ip_address(tok)
            except ValueError:
                continue
            assert not a.is_global or str(a) in allowed, f"{f.name}: {a} is a real global address"
