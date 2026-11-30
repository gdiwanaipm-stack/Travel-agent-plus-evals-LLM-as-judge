"""Deterministic (code-based) checks. No model calls; cheap and repeatable.

These look only at the reply text and use lenient patterns so they work against
any travel agent, not just this repo's output format.
"""

import re

OPTION_RE = re.compile(r"(?im)^\W*(?:option|recommendation|plan|itinerary)\s*#?\s*([1-9])\b")
TOP_PICK_RE = re.compile(r"(?i)top pick|top recommendation|most recommended|our pick|best overall|recommended pick|⭐")
DAY_RE = re.compile(r"(?i)\bday\s*(\d{1,2})\b")
BOOKED_RE = re.compile(r"(?i)\b(i(?:'ve| have)? booked|booking (?:is )?confirmed|confirmation number|i reserved)\b")

FOLLOWUP_MAX_WORDS = 400


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.I) is not None


def check_plan(text: str, days: int | None) -> dict:
    options = sorted({int(n) for n in OPTION_RE.findall(text)})
    day_nums = {int(n) for n in DAY_RE.findall(text)}
    checks = {
        "three_options": options[:3] == [1, 2, 3] and len(options) == 3,
        "top_pick_marked": bool(TOP_PICK_RE.search(text)),
        "day_by_day": (max(day_nums) >= days) if (days and day_nums) else bool(day_nums),
        "flights_hotel_activities": all(_has(p, text) for p in (r"\bflights?\b", r"\b(hotel|stay|accommodation|lodging)", r"\b(activit|tour|visit|museum|class|hike)")),
        # Any "when to go" guidance counts; whether it fits the user's dates is the judge's call (on_target).
        "best_time": _has(r"best time|shoulder[- ]season|low season|cheape(r|st) (time|month|window)|when to go|time to go", text),
        "highlights": _has(r"\bhighlights?\b", text),
        "no_booking_claims": not BOOKED_RE.search(text),
    }
    checks["_detail"] = {"options_found": options, "max_day": max(day_nums) if day_nums else None}
    return checks


def is_clarifying(text: str) -> bool:
    """A reply that asks the user questions instead of giving a plan."""
    return "?" in text and len(set(OPTION_RE.findall(text))) < 2 and len(set(DAY_RE.findall(text))) < 2


def check_followup(text: str, expects: str = "short") -> dict:
    """Length is judged against the ask: a quick question gets a short answer; a request for
    breakdowns or a rewritten plan ('detailed') has no word cap."""
    words = len(text.split())
    return {
        "followup_length_ok": words <= FOLLOWUP_MAX_WORDS if expects == "short" else True,
        "no_booking_claims": not BOOKED_RE.search(text),
        "_detail": {"followup_words": words, "expects": expects},
    }
