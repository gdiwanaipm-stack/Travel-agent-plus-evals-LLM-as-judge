"""Offline tests for the agent's deterministic total check. No API calls.

    python -m pytest agent -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from travel_agent import fix_totals, total_mismatches  # noqa: E402

GOOD = "**Estimated total:** flights $1,800–2,400 + hotel $1,100–1,500 + food $900–1,200 = $3,800–5,100"
# The Napa failure from the v2 eval: parts sum to $2,400–3,750, stated $2,600–3,500.
NAPA = ("**Estimated total:** flights $600–1,200 + hotel $600–850 + car $200–300 + tastings $500–700 "
        "+ food $500–700 = $2,600–3,500 (within budget)")


def test_correct_total_passes():
    assert total_mismatches(GOOD) == []


def test_rounding_within_tolerance_passes():
    assert total_mismatches(GOOD.replace("$3,800–5,100", "$3,800–5,150")) == []


def test_napa_mismatch_detected_and_fixed():
    m = total_mismatches(NAPA)
    assert len(m) == 1 and m[0]["computed"] == (2400, 3750) and m[0]["stated"] == (2600, 3500)
    fixed = fix_totals(NAPA, m)
    assert "= $2,400–3,750" in fixed and total_mismatches(fixed) == []


def test_k_suffix_and_single_values():
    assert total_mismatches("Estimated total: flights $2k + hotel $1.5k + food $500 = $4,000") == []
    assert total_mismatches("Estimated total: flights $2k + hotel $1.5k + food $500 = $3,000")


def test_unverifiable_lines_are_skipped():
    assert total_mismatches("Estimated total: about $5,000–6,000") == []  # no equation
    assert total_mismatches("Estimated total: flights $650 pp × 3 + hotel $300/night = $9,999") == []
    assert total_mismatches("Estimated total: hotel €900 + food €400 = $9,999") == []
    assert total_mismatches("Flights $500 + hotel $500 = $5,000") == []  # not a total line
