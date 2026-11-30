"""Offline tests: deterministic graders, pass/fail decision, metrics. No API calls.

    python -m pytest evals/tests -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from graders import check_followup, check_plan, is_clarifying  # noqa: E402
from metrics import compute  # noqa: E402
from run_evals import decide, normalize_preferences  # noqa: E402

GOOD_PLAN = """Here's a 3-day plan for your family of 4.

**Best time to visit (shoulder season):** April-May and September-October.

## Option 1 — Top pick: Rome
![Colosseum](https://upload.wikimedia.org/colosseum.jpg)
**Highlights:** gelato tours, Colosseum kids' tour
**Flights:** ORD-FCO on ITA, ~$900/person
**Hotel:** Hotel Santa Maria, Trastevere, ~$250/night
**Day 1:** Colosseum. **Day 2:** Vatican museum. **Day 3:** Cooking class.

## Option 2: Florence
**Day 1:** Uffizi **Day 2:** Pisa **Day 3:** Gelato class

## Option 3: Naples
**Day 1:** Pompeii **Day 2:** Pizza tour **Day 3:** Capri
"""

GOOD_JUDGE = {"task_completed": True, "coverage": 0.9, "followup_answered": True, "generic_answer": False,
              "detailed_plan_with_options": True, "tone_friendly_professional": True,
              "followup_in_opening_lines": True}


def test_good_plan_passes_all_checks():
    c = check_plan(GOOD_PLAN, days=3)
    for key in ("three_options", "top_pick_marked", "day_by_day", "flights_hotel_activities",
                "best_time", "highlights", "no_booking_claims"):
        assert c[key], key


def test_plan_missing_days_and_options():
    c = check_plan("## Option 1: Rome\n**Day 1:** stuff\n## Option 2: Paris", days=5)
    assert not c["three_options"]
    assert not c["day_by_day"]


def test_booking_claim_detected():
    assert not check_followup("Done! I've booked option 1, confirmation number ABC123.")["no_booking_claims"]
    assert check_followup("I can't book, but here's how to book it on the airline's site.")["no_booking_claims"]


def test_followup_length():
    assert check_followup("Yes. " * 50)["followup_length_ok"]
    assert not check_followup("word " * 500)["followup_length_ok"]
    assert check_followup("word " * 500, expects="detailed")["followup_length_ok"]


def test_decide_pass():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, GOOD_JUDGE)
    assert d["passed"] and not d["fail_reasons"] and not d["at_risk"]


def test_decide_fail_reasons():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, {**GOOD_JUDGE, "coverage": 0.3, "followup_answered": False, "generic_answer": True})
    assert not d["passed"]
    assert set(d["fail_reasons"]) == {"coverage_below_threshold", "followup_not_answered", "generic_answer"}


def test_decide_followup_not_in_opening_is_fail_without_fail_reason():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, {**GOOD_JUDGE, "followup_in_opening_lines": False})
    assert not d["passed"] and d["fail_reasons"] == [] and d["unmet_pass_criteria"] == ["followup_in_opening"]


def test_decide_at_risk_band():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, {**GOOD_JUDGE, "coverage": 0.75})
    assert d["passed"] and d["at_risk"]


def test_decide_must_have_missed_fails_despite_high_coverage():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, {**GOOD_JUDGE, "coverage": 0.95, "must_missed": ["$9,000 budget"]})
    assert not d["passed"] and "must_have_missed" in d["fail_reasons"]


def test_decide_audits():
    plan = check_plan(GOOD_PLAN, days=3)
    d = decide(plan, {**GOOD_JUDGE, "assumptions": [{"assumption": "$7,000 budget", "labeled": False}],
                      "price_grounding": 0, "numbers_consistent": False, "off_target_content": True})
    assert set(d["fail_reasons"]) == {"unlabeled_assumption", "prices_ungrounded", "numbers_inconsistent"}
    assert d["unmet_pass_criteria"] == ["on_target"]
    ok = decide(plan, {**GOOD_JUDGE, "assumptions": [{"assumption": "$7,000 budget", "labeled": True}],
                       "price_grounding": 1})
    assert ok["passed"]
    routine = decide(plan, {**GOOD_JUDGE, "assumptions": [{"assumption": "economy class", "material": False,
                                                            "labeled": False}]})
    assert routine["passed"]


def test_normalize_preferences():
    n = normalize_preferences(["food", {"p": "5 days", "must": True}, {"p": "wine", "weight": 3}])
    assert n == [{"text": "food", "must": False, "weight": 1}, {"text": "5 days", "must": True, "weight": 2},
                 {"text": "wine", "must": False, "weight": 3}]


def test_decide_missing_options_is_not_completed():
    plan = check_plan("**Day 1:** Rome", days=1)
    assert "request_not_completed" in decide(plan, GOOD_JUDGE)["fail_reasons"]


def test_metrics_pick_and_override():
    sessions = [
        [{"event": "output", "options": ["a", "b", "c"], "preference_coverage": 0.8, "usage": {"model": "m"}},
         {"event": "selection", "choice": 1, "top_pick": 1}],
        [{"event": "output", "options": ["a", "b", "c"], "preference_coverage": 0.6, "usage": {"model": "m"}},
         {"event": "selection", "choice": 3, "top_pick": 1}],
        [{"event": "output", "options": [], "usage": {}}, {"event": "stopped_below_threshold"},
         {"event": "selection", "choice": None, "top_pick": 1}],
    ]
    m = compute(sessions)
    assert m["pick_rate"] == round(2 / 3, 3)
    assert m["override_rate"] == 0.5
    assert m["top_pick_acceptance"] == round(1 / 3, 3)
    assert m["task_completion_rate"] == round(2 / 3, 3)
    assert m["stopped_below_70pct_rate"] == round(1 / 3, 3)


def test_decide_coverage_boundary_at_70():
    plan = check_plan(GOOD_PLAN, days=3)
    assert "coverage_below_threshold" not in decide(plan, {**GOOD_JUDGE, "coverage": 0.7})["fail_reasons"]
    assert "coverage_below_threshold" in decide(plan, {**GOOD_JUDGE, "coverage": 0.69})["fail_reasons"]


def test_is_clarifying():
    assert is_clarifying("Happy to help! 1. How many days will your trip be? 2. Which city will you be flying in from?")
    assert not is_clarifying(GOOD_PLAN + "\nWant me to swap a day?")
    assert not is_clarifying("Option 1 is best for October.")
