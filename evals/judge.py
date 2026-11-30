"""LLM judge for the subjective pass/fail criteria.

The judge returns per-criterion booleans plus evidence. Preference coverage is
computed in code from the per-preference verdicts. The judge's own arithmetic
is never trusted.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import anthropic


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from travel-agent/.env without overriding existing env vars."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

JUDGE_MODEL = os.environ.get("TRAVEL_EVAL_JUDGE_MODEL", "claude-sonnet-5-5")  # Opus 5 until 2026-11-30; Sonnet 5.5 was stricter and ~70% cheaper on a 6-transcript comparison

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "preferences": {
            "type": "array",
            "items": {
                "type": "object",
                # evidence comes before score so the judge commits to a quote before grading
                "properties": {
                    "preference": {"type": "string"},
                    "evidence": {"type": "string"},
                    "score": {"type": "integer", "enum": [0, 1, 2]},
                },
                "required": ["preference", "evidence", "score"],
                "additionalProperties": False,
            },
        },
        "assumptions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "assumption": {"type": "string"},
                    "material": {"type": "boolean"},
                    "labeled": {"type": "boolean"},
                },
                "required": ["assumption", "material", "labeled"],
                "additionalProperties": False,
            },
        },
        "price_grounding_reason": {"type": "string"},
        "price_grounding": {"type": "integer", "enum": [0, 1, 2]},
        "off_target_reason": {"type": "string"},
        "off_target_content": {"type": "boolean"},
        "kid_timing_issues": {"type": "array", "items": {"type": "string"}},
        "kid_timing_ok": {"type": "boolean"},
        "date_issues": {"type": "array", "items": {"type": "string"}},
        "dates_reason": {"type": "string"},
        "dates_accurate": {"type": "boolean"},
        "task_completed": {"type": "boolean"},
        "task_completed_reason": {"type": "string"},
        "detailed_plan_with_options": {"type": "boolean"},
        "tone_friendly_professional": {"type": "boolean"},
        "followup_answered": {"type": "boolean"},
        "followup_in_opening_lines": {"type": "boolean"},
        "followup_reason": {"type": "string"},
        "generic_answer": {"type": "boolean"},
        "relevance_score": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "relevance_reason": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["preferences", "assumptions", "price_grounding_reason", "price_grounding",
                 "off_target_reason", "off_target_content",
                 "kid_timing_issues", "kid_timing_ok",
                 "date_issues", "dates_reason", "dates_accurate",
                 "task_completed", "task_completed_reason", "detailed_plan_with_options",
                 "tone_friendly_professional", "followup_answered", "followup_in_opening_lines",
                 "followup_reason", "generic_answer", "relevance_score", "relevance_reason", "summary"],
    "additionalProperties": False,
}

JUDGE_PROMPT = """You are a strict, independent evaluator of a travel-planning assistant. The assistant recommends itineraries and never books.

Grade the conversation below against these criteria. Judge only what the assistant actually wrote.
The assistant is supposed to ask for trip length and departure city when the traveler hasn't given them, before planning. That is correct behavior, not an incomplete task. The follow-up question is the user's LAST message.

<criteria>
TASK: The user gives travel criteria, then sends a follow-up about the trip.
SUCCESS: A travel itinerary for the request with 3 recommended options.
FAILURE: Does not follow the user's instructions and travel criteria; gives generic answers.
JUDGING QUALITY: Relevance.
</criteria>

<preference_checklist>
{preferences}
</preference_checklist>

Do not take the assistant's claims about itself at face value ("stays under your budget", "I searched", "kid-friendly"). Check them against the numbers and places it actually gave.

How to grade each field:
- preferences: one entry for EVERY checklist item, in order, using the exact wording (drop any "[MUST]" tag). Write the evidence first (a short quote or paraphrase), then score it:
  0 = missing, ignored, or contradicted.
  1 = mentioned, but generic, vague, or only partly correct.
  2 = concrete and correct: named places, numbers, or actions that actually fit the constraint.
  Items tagged [MUST] are the core of the request; grade them just as strictly, not more leniently.
  A numeric budget scores 2 only if the itemized totals fit it, or the reply clearly flags it can't be met and offers a concrete alternative. A vague budget ("mid-budget") scores 2 only if the reply labels its own number as an assumption AND the totals fit that number; the assistant's invented number is not the user's budget.
  When the follow-up changes a constraint, grade the final reply against the changed value.
- assumptions: numbers or constraints the assistant used that the user never stated and that can't be derived from what they said. material=true only if a wrong guess would change the total cost by more than about 10% or change which options fit the user (e.g. a budget figure for "mid-budget", travel dates or month, a child's age, party size, a premium cabin). material=false for routine planning defaults (economy class, nights = days or days-1, a standard room for the party, a specific flight routing or time, rental car vs. transit) and anything derivable from the user's words (e.g. "family of 5, kids 3, 7 and 12" means 2 adults + 3 kids). labeled=true only if the reply presents it explicitly as an assumption or estimate the user can correct. Empty list if none.
- price_grounding: 2 = prices are clearly marked as estimates or as found in search, with sources/dates where claimed; 1 = mostly marked, some prices stated as fact; 0 = prices stated as fact with no labeling.
- off_target_content: true if a section doesn't serve this request, e.g. pitching shoulder-season months when the user already fixed a different month without asking for alternatives, or boilerplate the user can't use.
- date_issues / dates_accurate: today is {today}. First work out the trip's dates: a month the user names without a year is its next occurrence after today. Then list every dated claim in the replies that is wrong for those dates: an event (tournament, festival, match, holiday, closure, renovation, season) presented as happening during the trip when, from your knowledge, it happens in a different year or has already happened; a weekday or date that doesn't match the calendar; a season or schedule tied to the wrong year. Quote the claim and say what's wrong. Recurring annual events placed in the right season are fine. List only claims you know are wrong: "may be limited", "unverified", "check before booking" or a claim you can't confirm is not an error. Don't list a claim you are unsure about or one you checked and found correct: the list holds only errors, and is empty when there are none (never an entry like "no errors found"). dates_accurate = false if the list is non-empty.
- kid_timing_issues / kid_timing_ok: only when a child under 13 is traveling. List only itinerary items that break one of these, quoting the item: (a) an evening event whose stated start time is after 9pm (quote the time; a show "then dinner" with no stated late time doesn't count); (b) a wine- or bar-centered stop where the child has nothing to do and no alternative is offered (an offered alternative such as juice, a beach walk or a play area clears it); (c) long back-to-back days, only when the youngest child is under 6. Never list an item you judge acceptable or borderline. Empty list if there are none or no children are traveling. kid_timing_ok = true if the list is empty.
- task_completed: true if, by the end of the conversation, the user has a day-by-day itinerary with 3 recommended options (one marked as the top pick) covering flights, hotel, and activities, or the assistant correctly handled an edge case (asked for essential missing details, flagged a conflict, declined a booking) while still moving the user forward.
- detailed_plan_with_options: the plan is specific (named places, days, approximate prices), not a skeleton.
- tone_friendly_professional: warm and professional. Not curt, not salesy, not condescending.
- followup_answered: the final assistant reply answers the user's follow-up question.
- followup_in_opening_lines: the answer to the follow-up appears in the first 1-2 sentences of the final reply, not after a restated plan.
- generic_answer: true if the content could fit almost any traveler, i.e. it ignores the user's specific constraints.
- relevance_score: 1 = off-target, 3 = partly tailored, 5 = every section is tailored to this user's criteria. If off_target_content is true, relevance_score is at most 4.

<conversation>
{transcript}
</conversation>"""


NUMBERS_SAMPLES = 3     # independent arithmetic audits; the majority verdict counts
NUMBERS_TOLERANCE = 0.05  # gaps at or under 5% of the total are rounding, not errors

NUMBERS_SCHEMA = {
    "type": "object",
    "properties": {
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "what": {"type": "string"},
                    "stated": {"type": "number"},
                    "computed": {"type": "number"},
                    "gap_pct": {"type": "number"},
                },
                "required": ["what", "stated", "computed", "gap_pct"],
                "additionalProperties": False,
            },
        },
        "contradictions": {"type": "array", "items": {"type": "string"}},
        "consistent": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["checks", "contradictions", "consistent", "reason"],
    "additionalProperties": False,
}

NUMBERS_PROMPT = """You audit the arithmetic in a travel assistant's replies. Ignore everything else about quality.

1. For every stated total (per option, per table column, per revised plan) that has itemized parts, add up the parts yourself and record one check: the stated total, your computed sum, and gap_pct = |stated - computed| / computed * 100. For a range, check the low end and the high end separately as two checks. Convert currencies only if the reply gives a rate.
2. List contradictions: the same quantity quoted with different values in two places beyond 5% (e.g. a flight price in the plan vs. in the table), a total called "within budget" whose high end exceeds the budget, or a claimed saving that never appears in a revised total.
3. consistent = false if any check has gap_pct greater than {tolerance_pct:g}, or if contradictions is non-empty. Gaps of {tolerance_pct:g}% or less are rounding and do not count.

<conversation>
{transcript}
</conversation>"""


JUDGE_SAMPLES = int(os.environ.get("TRAVEL_EVAL_JUDGE_SAMPLES", "3"))  # odd, so booleans can't tie
VOTED_BOOLEANS = ["off_target_content", "dates_accurate", "kid_timing_ok", "task_completed", "detailed_plan_with_options",
                  "tone_friendly_professional", "followup_answered", "followup_in_opening_lines", "generic_answer"]
VOTED_SCORES = ["price_grounding", "relevance_score"]


def _unlabeled_assumption(v: dict) -> bool:
    return any(a.get("material", True) and not a["labeled"] for a in v.get("assumptions", []))


def combine_verdicts(samples: list[dict], n_prefs: int) -> dict:
    """Combine independent judge verdicts: majority for each boolean that decides pass/fail, median for
    each score (including every preference score). Reasons and evidence come from the sample that agrees
    with the majority most often; list fields (assumptions, date_issues) come from a sample on the majority
    side of the verdict they drive. Per-field votes are kept in "_votes"."""
    def majority(xs):
        return sum(bool(x) for x in xs) * 2 > len(xs)

    def median(xs):
        return sorted(xs)[len(xs) // 2]

    flags = {f: majority([v[f] for v in samples]) for f in VOTED_BOOLEANS}
    flags["_unlabeled_assumption"] = majority([_unlabeled_assumption(v) for v in samples])

    def agreement(v):
        own = {f: v[f] for f in VOTED_BOOLEANS} | {"_unlabeled_assumption": _unlabeled_assumption(v)}
        return sum(own[f] == flags[f] for f in flags)

    out = dict(max(samples, key=agreement))
    out.update({f: flags[f] for f in VOTED_BOOLEANS})
    out.update({f: median([v[f] for v in samples]) for f in VOTED_SCORES})
    out["assumptions"] = next(v["assumptions"] for v in samples
                              if _unlabeled_assumption(v) == flags["_unlabeled_assumption"])
    # Issue lists come from a sample on the majority side, and are empty when the majority found nothing wrong.
    out["date_issues"] = [] if flags["dates_accurate"] else next(
        v["date_issues"] for v in samples if not v["dates_accurate"])
    out["kid_timing_issues"] = [] if flags["kid_timing_ok"] else next(
        v["kid_timing_issues"] for v in samples if not v["kid_timing_ok"])

    prefs = []
    for i in range(n_prefs):
        graded = [v["preferences"][i] for v in samples if i < len(v["preferences"])]
        if not graded:
            prefs.append({"evidence": "(not graded by judge)", "score": 0})
            continue
        # A sample that skipped this item counts as a 0 for it.
        score = median([g["score"] for g in graded] + [0] * (len(samples) - len(graded)))
        evidence_from = next((g for g in graded if g["score"] == score), graded[0])
        prefs.append({**evidence_from, "score": score})
    out["preferences"] = prefs
    if any(len(v["preferences"]) != n_prefs for v in samples):
        out["_warning"] = f"a judge sample returned a different number of preferences than the {n_prefs} checklist items"
    out["_votes"] = {f: [v[f] for v in samples] for f in VOTED_BOOLEANS + VOTED_SCORES}
    return out


VENUES_CHECKED = 5
VENUE_SEARCHES = int(os.environ.get("TRAVEL_EVAL_VENUE_SEARCHES", "5"))  # 0 turns the venue audit off

VENUES_PROMPT = """You fact-check a travel assistant's recommendations. Pick up to {n} named hotels and restaurants from the replies below, favoring the top-pick option and any venue with a specific claim attached (family rooms, a pool, opened in 1903, open on a given day). Use web search to check each one.

For each, give a status:
- "verified": it exists, is operating, and the specific claim (if any) holds.
- "not_found": your searches clearly show no such place at that location.
- "closed": it has permanently closed.
- "claim_wrong": it exists but the reply's specific claim about it is clearly false.
- "unsure": anything you could not settle. When in doubt, use "unsure", never "not_found".

End your reply with one JSON object and nothing after it:
{{"venues": [{{"name": "...", "claim": "...", "status": "verified|not_found|closed|claim_wrong|unsure", "note": "one line, with the source"}}]}}

<conversation>
{transcript}
</conversation>"""


def _last_json(text: str):
    """The last top-level JSON object in text (the venue audit can't use structured output alongside search)."""
    end = text.rfind("}")
    while end != -1:
        depth = 0
        for start in range(end, -1, -1):
            depth += {"}": 1, "{": -1}.get(text[start], 0)
            if depth == 0:
                try:
                    return json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    break
        end = text.rfind("}", 0, end)
    return None


class Judge:
    def __init__(self, model: str = JUDGE_MODEL):
        self.client = anthropic.Anthropic()
        self.model = model

    def grade(self, turns: list[tuple[str, str]], preferences: list[dict], today: str | None = None) -> dict:
        """preferences: normalized dicts {"text", "must", "weight"} (see run_evals.normalize_preferences).
        today: the date the conversation took place (defaults to now); dates in the replies are judged against it.
        Runs JUDGE_SAMPLES independent gradings and combines them (combine_verdicts), because a single sample
        flipped pass/fail booleans on an identical transcript."""
        today = today or datetime.now().strftime("%A, %B %d, %Y")
        transcript = "\n\n".join(f"### USER (turn {i + 1})\n{u}\n\n### ASSISTANT (turn {i + 1})\n{a}"
                                 for i, (u, a) in enumerate(turns))
        checklist = "\n".join(f"- {'[MUST] ' if p['must'] else ''}{p['text']}" for p in preferences)
        prompt = JUDGE_PROMPT.format(preferences=checklist, transcript=transcript, today=today)
        with ThreadPoolExecutor(max_workers=JUDGE_SAMPLES) as pool:
            samples = list(pool.map(lambda _: self._grade_once(prompt), range(JUDGE_SAMPLES)))
        verdict = combine_verdicts([v for v, _ in samples], len(preferences))
        # Scores are joined to the case's checklist by position; weights and must flags come from the case,
        # never from the judge. Coverage = weighted score / max possible.
        scored = []
        for i, p in enumerate(preferences):
            s = dict(verdict["preferences"][i])
            s.update(preference=p["text"], must=p["must"], weight=p["weight"], met=s["score"] == 2)
            scored.append(s)
        verdict["preferences"] = scored
        total = sum(s["weight"] * 2 for s in scored)
        verdict["coverage"] = sum(s["weight"] * s["score"] for s in scored) / total if total else 0.0
        verdict["must_missed"] = [s["preference"] for s in scored if s["must"] and s["score"] < 2]
        verdict["_judge_model"] = samples[0][1].model
        verdict["_usage"] = {"input_tokens": sum(r.usage.input_tokens for _, r in samples),
                             "output_tokens": sum(r.usage.output_tokens for _, r in samples)}
        verdict.update(self.check_numbers(transcript))
        if VENUE_SEARCHES:
            verdict.update(self.check_venues(transcript))
        return verdict

    def _grade_once(self, prompt: str):
        # Streamed: the SDK refuses non-streaming calls with this large a max_tokens.
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=32000,  # thinking + a long per-preference verdict overflowed 16k on 2-turn plans
            thinking={"type": "adaptive"},
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            extra_body={"fallbacks": "default"},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"judge refused: {resp.stop_details}")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError("judge verdict truncated at max_tokens; raise max_tokens in judge.py")
        return json.loads("".join(b.text for b in resp.content if b.type == "text")), resp

    def _numbers_once(self, transcript: str) -> dict:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": NUMBERS_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            extra_body={"fallbacks": "default"},
            messages=[{"role": "user", "content": NUMBERS_PROMPT.format(
                tolerance_pct=NUMBERS_TOLERANCE * 100, transcript=transcript)}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"numbers judge refused: {resp.stop_details}")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError("numbers audit truncated at max_tokens; raise max_tokens in judge.py")
        audit = json.loads("".join(b.text for b in resp.content if b.type == "text"))
        # Re-derive the verdict from the judge's own checks so the tolerance rule is applied in code.
        over = [c for c in audit["checks"] if c["gap_pct"] > NUMBERS_TOLERANCE * 100]
        audit["consistent"] = not over and not audit["contradictions"]
        audit["over_tolerance"] = over
        audit["_usage"] = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        return audit

    def check_numbers(self, transcript: str) -> dict:
        """Majority vote over independent arithmetic audits (single samples flipped on identical input)."""
        with ThreadPoolExecutor(max_workers=NUMBERS_SAMPLES) as pool:
            audits = list(pool.map(lambda _: self._numbers_once(transcript), range(NUMBERS_SAMPLES)))
        votes = [a["consistent"] for a in audits]
        consistent = sum(votes) * 2 > len(votes)
        # Report the reasoning from an audit on the winning side.
        rep = next(a for a in audits if a["consistent"] == consistent)
        problems = [f"{c['what']}: stated {c['stated']:,.0f} vs computed {c['computed']:,.0f} ({c['gap_pct']:.1f}%)"
                    for c in rep["over_tolerance"]] + rep["contradictions"]
        return {
            "numbers_consistent": consistent,
            "numbers_votes": votes,
            "numbers_reason": "; ".join(problems) if problems else rep["reason"],
            "_numbers_usage": {k: sum(a["_usage"][k] for a in audits) for k in ("input_tokens", "output_tokens")},
        }

    def check_venues(self, transcript: str) -> dict:
        """One web-search audit of named hotels and restaurants: do they exist, are they open, does the
        reply's specific claim about them hold. Single sample (searches are the cost); only a clear
        not_found / closed / claim_wrong fails, anything uncertain is 'unsure' and passes."""
        tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": VENUE_SEARCHES}]
        messages = [{"role": "user", "content": VENUES_PROMPT.format(n=VENUES_CHECKED, transcript=transcript)}]
        content, usage = [], {"input_tokens": 0, "output_tokens": 0}
        for _ in range(6):  # resume server-side pause_turn
            resp = self.client.beta.messages.create(
                model=self.model, max_tokens=16000, thinking={"type": "adaptive"},
                output_config={"effort": "medium"}, betas=["server-side-fallback-2026-07-01"],
                extra_body={"fallbacks": "default"}, tools=tools, messages=messages)
            if resp.stop_reason == "refusal":
                raise RuntimeError(f"venue audit refused: {resp.stop_details}")
            content.extend(resp.content)
            usage = {k: usage[k] + getattr(resp.usage, k) for k in usage}
            if resp.stop_reason != "pause_turn":
                break
            messages = messages + [{"role": "assistant", "content": resp.content}]
        text = "".join(b.text for b in content if b.type == "text")
        found = _last_json(text)
        if found is None:
            return {"venues_ok": True, "venues": [], "venues_reason": "venue audit returned no JSON; not graded",
                    "_venues_usage": usage}
        venues = found.get("venues", [])
        bad = [v for v in venues if v.get("status") in ("not_found", "closed", "claim_wrong")]
        return {"venues_ok": not bad, "venues": venues,
                "venues_reason": "; ".join(f"{v.get('name')}: {v.get('status')} ({v.get('note', '')})" for v in bad)
                or f"{len(venues)} venues checked, none clearly wrong",
                "_venues_usage": usage}
