"""LLM judge for the subjective pass/fail criteria.

The judge returns per-criterion booleans plus evidence. Preference coverage is
computed in code from the per-preference verdicts. The judge's own arithmetic
is never trusted.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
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

JUDGE_MODEL = os.environ.get("TRAVEL_EVAL_JUDGE_MODEL", "claude-opus-5")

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


class Judge:
    def __init__(self, model: str = JUDGE_MODEL):
        self.client = anthropic.Anthropic()
        self.model = model

    def grade(self, turns: list[tuple[str, str]], preferences: list[dict]) -> dict:
        """preferences: normalized dicts {"text", "must", "weight"} (see run_evals.normalize_preferences)."""
        transcript = "\n\n".join(f"### USER (turn {i + 1})\n{u}\n\n### ASSISTANT (turn {i + 1})\n{a}"
                                 for i, (u, a) in enumerate(turns))
        checklist = "\n".join(f"- {'[MUST] ' if p['must'] else ''}{p['text']}" for p in preferences)
        prompt = JUDGE_PROMPT.format(preferences=checklist, transcript=transcript)
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            extra_body={"fallbacks": "default"},
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"judge refused: {resp.stop_details}")
        verdict = json.loads("".join(b.text for b in resp.content if b.type == "text"))
        # Scores are joined to the case's checklist by position; weights and must flags come from the case,
        # never from the judge. Coverage = weighted score / max possible.
        returned = verdict["preferences"]
        if len(returned) != len(preferences):
            verdict["_warning"] = f"judge returned {len(returned)} preferences for {len(preferences)} checklist items"
        # Align strictly to the checklist: extras are dropped, missing items score 0.
        scored = []
        for i, p in enumerate(preferences):
            s = dict(returned[i]) if i < len(returned) else {"evidence": "(not graded by judge)", "score": 0}
            s.update(preference=p["text"], must=p["must"], weight=p["weight"], met=s["score"] == 2)
            scored.append(s)
        verdict["preferences"] = scored
        total = sum(s["weight"] * 2 for s in scored)
        verdict["coverage"] = sum(s["weight"] * s["score"] for s in scored) / total if total else 0.0
        verdict["must_missed"] = [s["preference"] for s in scored if s["must"] and s["score"] < 2]
        verdict["_judge_model"] = resp.model
        verdict["_usage"] = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        verdict.update(self.check_numbers(transcript))
        return verdict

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
        audit = json.loads("".join(b.text for b in resp.content if b.type == "text"))
        # Re-derive the verdict from the judge's own checks so the tolerance rule is applied in code.
        over = [c for c in audit["checks"] if c["gap_pct"] > NUMBERS_TOLERANCE * 100]
        audit["consistent"] = not over and not audit["contradictions"]
        audit["over_tolerance"] = over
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
        }
