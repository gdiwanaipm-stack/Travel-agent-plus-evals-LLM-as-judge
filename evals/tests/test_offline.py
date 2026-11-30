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


def test_decide_dates_inaccurate_fails():
    plan = {"three_options": True, "day_by_day": True}
    d = decide(plan, {**GOOD_JUDGE, "dates_accurate": False,
                      "date_issues": ["World Cup from June 11 presented as during a 2027 trip"]})
    assert not d["passed"] and "dates_inaccurate" in d["fail_reasons"]
    assert decide(plan, GOOD_JUDGE)["passed"]  # older verdicts without the field still pass


def test_judge_prompt_formats_with_today():
    from judge import JUDGE_PROMPT
    out = JUDGE_PROMPT.format(preferences="- x", transcript="t", today="Monday, November 30, 2026")
    assert "today is Monday, November 30, 2026" in out


def _sample(**over):
    base = {"off_target_content": False, "dates_accurate": True, "kid_timing_ok": True, "kid_timing_issues": [], "task_completed": True,
            "detailed_plan_with_options": True, "tone_friendly_professional": True, "followup_answered": True,
            "followup_in_opening_lines": True, "generic_answer": False, "price_grounding": 2, "relevance_score": 5,
            "assumptions": [], "date_issues": [], "followup_reason": "ok",
            "preferences": [{"preference": "a", "evidence": "e", "score": 2}, {"preference": "b", "evidence": "e", "score": 2}]}
    return {**base, **over}


def test_combine_verdicts_majority_overrides_one_flipped_sample():
    from judge import combine_verdicts
    flipped = _sample(followup_in_opening_lines=False, followup_reason="second paragraph")
    out = combine_verdicts([_sample(), flipped, _sample()], 2)
    assert out["followup_in_opening_lines"] is True
    assert out["followup_reason"] == "ok"  # reasons come from a sample on the majority side
    assert out["_votes"]["followup_in_opening_lines"] == [True, False, True]


def test_combine_verdicts_median_scores_and_list_fields_follow_majority():
    from judge import combine_verdicts
    bad = {"assumption": "$7,000 budget", "material": True, "labeled": False}
    s1 = _sample(price_grounding=0, assumptions=[bad],
                 preferences=[{"preference": "a", "evidence": "x", "score": 0}, {"preference": "b", "evidence": "e", "score": 1}])
    s2 = _sample(dates_accurate=False, date_issues=["World Cup in 2027"])
    s3 = _sample(dates_accurate=False, date_issues=["World Cup in 2027"], price_grounding=1)
    out = combine_verdicts([s1, s2, s3], 2)
    assert out["price_grounding"] == 1
    assert [p["score"] for p in out["preferences"]] == [2, 2]
    assert out["assumptions"] == []  # 2 of 3 found no unlabeled assumption
    assert out["dates_accurate"] is False and out["date_issues"] == ["World Cup in 2027"]


def test_combine_verdicts_missing_preference_counts_as_zero():
    from judge import combine_verdicts
    short = _sample(preferences=[{"preference": "a", "evidence": "e", "score": 2}])
    out = combine_verdicts([short, short, _sample()], 2)
    assert out["preferences"][1]["score"] == 0 and "_warning" in out



def test_decide_kid_timing_and_venue_fail():
    plan = {"three_options": True, "day_by_day": True}
    d = decide(plan, {**GOOD_JUDGE, "kid_timing_ok": False, "venues_ok": False})
    assert {"kid_timing", "venue_unverified"} <= set(d["fail_reasons"])


def test_combine_verdicts_issue_lists_empty_when_majority_fine():
    from judge import combine_verdicts
    noisy = _sample(date_issues=["No clearly wrong dates were found."])  # dates_accurate stays True
    out = combine_verdicts([noisy, noisy, _sample()], 2)
    assert out["dates_accurate"] is True and out["date_issues"] == []
    late = _sample(kid_timing_ok=False, kid_timing_issues=["9:30pm flamenco"])
    out = combine_verdicts([late, late, _sample()], 2)
    assert out["kid_timing_ok"] is False and out["kid_timing_issues"] == ["9:30pm flamenco"]


def test_last_json_takes_final_object():
    from judge import _last_json
    text = 'I checked {"draft": 1}. Final:\n{"venues": [{"name": "Can Sol\u00e9", "status": "verified"}]}'
    assert _last_json(text)["venues"][0]["status"] == "verified"
    assert _last_json("no json here") is None



def test_metrics_override_reasons_grouped_by_theme():
    sel = lambda c, picked=None, reason=None: {"event": "selection", "choice": c, "top_pick": 1,  # noqa: E731
                                               "picked_option": picked, "reason": reason}
    sessions = [[sel(1)],
                [sel(3, "Option 3: Madrid + Seville", "Cheaper, and we only have $6k")],
                [sel(2, "Option 2: Barcelona base", "less packing, slower pace for our son")],
                [sel(None, None, None)]]
    r = compute(sessions)["override_reasons"]
    assert r["passed_over_top_pick"] == 3 and r["with_reason"] == 2
    assert r["themes"]["cost"] == 1 and r["themes"]["pace_or_length"] == 1 and r["themes"]["kids_or_family"] == 1
    assert r["picked_instead"]["none of the options"] == 1
    assert r["examples"][0]["picked"] == "Option 3: Madrid + Seville"


def test_reason_themes_falls_back_to_other():
    from metrics import reason_themes
    assert reason_themes("just a gut feeling") == ["other"]
