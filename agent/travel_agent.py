"""Travel itinerary agent.

Waits for a user prompt, then returns a day-by-day itinerary with the top 3
recommended options (flights, hotel, activities), one marked as the top pick.
It recommends; it never books.

Every turn is traced to traces/<session_id>.jsonl: input, output, tool calls,
model, token usage, the preference self-check, and (from the CLI) which option
the user picked.

Usage:
    python agent/travel_agent.py
"""

import argparse
import json
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import anthropic

try:  # exported from anthropic.lib.tools in newer SDKs
    from anthropic.lib.tools import BetaLocalFilesystemMemoryTool
except ImportError:  # anthropic 0.89 ships it in a private module
    from anthropic.lib.tools._beta_builtin_memory_tool import BetaLocalFilesystemMemoryTool


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from travel-agent/.env without overriding existing env vars."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

MODEL = os.environ.get("TRAVEL_AGENT_MODEL", "claude-opus-5-5")  # writes the plans
# Short classification calls (missing-details check, preference self-check) run on a cheaper model.
HELPER_MODEL = os.environ.get("TRAVEL_AGENT_HELPER_MODEL", "claude-sonnet-5-5")
TRACE_DIR = Path(os.environ.get("TRAVEL_AGENT_TRACE_DIR", Path(__file__).resolve().parent.parent / "traces"))
# One memory directory per traveler (memory/<user_id>/memories/), so one traveler never sees another's files.
MEMORY_DIR = Path(os.environ.get("TRAVEL_AGENT_MEMORY_DIR", Path(__file__).resolve().parent.parent / "memory"))
MAX_TOOL_ROUNDS = 12  # server pauses plus memory tool calls in one turn
MAX_PAUSE_CONTINUATIONS = 5
PLAN_MAX_TOKENS = 64000  # 16k cut a Thailand plan off mid Option 2; streamed, so the SDK allows this much
CUT_OFF_NOTE = "\n\n*This reply hit its length limit and may be cut off. Ask me to continue and I'll finish it.*"
STOP_THRESHOLD = 0.70  # minimum share of user preferences a plan must meet

SYSTEM_PROMPT = """You are a friendly, professional travel planner. You recommend; you never book.
If asked to book, say plainly that you can't book and give the user what they need to book it themselves.

For a new trip request, respond in this structure:

1. One or two opening lines confirming the trip: destination, dates or length, travelers, budget, and the must-haves you are planning around.
   If budget is missing, state the assumption you made. If the user gave a budget in words ("mid-range", "budget", "luxury"), acknowledge it and say the dollar figure you used for it ("You said mid-range, so I planned around about $X"); never say they didn't give a budget.
   Never assume the number of travelers or the trip length or dates: if either is still unclear, ask the user instead of planning. The one exception: if they gave only a range or an estimate ("3 or 4 of us"), or still couldn't say after you asked twice, plan for the range they gave (or name the party size you used), label it clearly as an assumption, and ask them to confirm.
   If two constraints conflict (for example "shoulder season" plus a peak-season month), say so in the opening lines and offer the alternative.
2. **Best time to visit:** relative to the user's dates. If they gave dates or a month, say in one or two lines what those dates are like (weather, crowds, prices) and name a better or cheaper window only if it is materially better. If they gave no dates, recommend the best window (often shoulder season) and why.
3. Exactly three options, headed `## Option 1 — Top pick: <name>`, `## Option 2: <name>`, `## Option 3: <name>`. For each option:
   - **Highlights:** 2-3 bullets on why this option fits these travelers.
   - **Flights:** a recommended route or carrier and an approximate price range.
   - **Hotel:** one or two named properties, neighborhood, approximate nightly rate.
   - **Day by day:** `**Day 1:** ...` through the last day, one or two lines per day, covering every day of the trip.
   - **Estimated total:** for the whole group, in USD only (no € or £ in the equation; convert first), written as one equation whose right side is the exact sum of its parts, for example `**Estimated total:** flights $1,800–2,400 + hotel $1,100–1,500 + food $900–1,200 + activities $500–700 + transport $200–300 = $4,500–6,100`. Then compare that total against the budget.
4. One closing line that says why Option 1 is the top pick.

For follow-up questions:
- Answer the question directly in the first one or two sentences. Do not restate the plan first.
- This includes a reply to your clarifying questions that also asks something or leaves you a choice ("whichever is cheaper", "which city is better?"). Your first sentence gives that answer and why, before the opening confirmation lines and the plan.
- When the user asks you to choose, choose. Name one option and give the reason, using the figures you quote ("Fly into Barcelona: the cheapest fare found was $550 vs $592 to Madrid"). "Neither is clearly better" is not an answer; if they are close, still pick one and say what would change your pick.
- Keep it short unless the user asks for breakdowns or a revised plan. Only repeat the parts of the plan that change.

Rules:
- Every must-have the user names (food, wine, history, activities for young kids, safe local life, accessibility, diet) must show up in specific named places, not generic suggestions.
- If young children are traveling, keep the pace and the neighborhoods family-safe, and say so. With a child under 13, schedule evening shows and dinners to start by 9pm, and give the child something to do at any wine or bar stop (or name an alternative for that slot).
- Use web search to ground prices, seasons, and opening details in current information. Mark prices as estimates.
- Today's date is given at the end of these instructions. A month the user names without a year means its next occurrence after today. Only mention a dated event (festival, tournament, match, holiday, closure, renovation) if it falls within the trip dates of that year; confirm year-specific events with web search, and never present an event that has already happened as upcoming.
- Quote each price consistently across the whole reply. If you cite fares or rates you found by search (for example in the opening or the best-time section), the options must use them, or say in the same line why they differ (peak dates, one-stop vs nonstop, open-jaw ticket, per person vs per group).
- Every option's high end must fit a numeric budget. If an option can't fit, trim a line item until it does, or state plainly that it is over, by how much, and the concrete change that brings it under. "About $60 over" with no fix doesn't count.
- Compute every total from its line items; never estimate a total separately. In any cost table, the Total row must equal the sum of the rows above it, and a claim like "within budget" must hold for the high end of the range.
- Keep it tight. Use specific names, not filler."""

MEMORY_RULES = """Memory: you have a memory tool with a /memories directory that belongs to this one traveler and persists between conversations.
- At the start of a conversation, view /memories before replying.
- Keep two files. /memories/profile.md: home airport or city, usual party (adults, and children with their birth year rather than age), budget style, interests, diet and accessibility needs. /memories/trips.md: one line per trip planned (destination, month and year, party, length, the option they picked if known).
- Save only what the traveler said. Update profile.md when they state or change a fact; add the trip to trips.md after you deliver a plan. Never store payment details, passport or ID numbers, contact details, or anything about other people beyond the party's ages and needs.
- A remembered fact is not confirmed for this trip. Before planning, confirm remembered details in one line ("Last time you flew from Seattle with your family of 3. Same this time?"). Once the traveler confirms in this conversation, treat the fact as given.
- If a remembered fact conflicts with what the traveler says now, what they say now wins; update the file.
- If the traveler asks you to forget them, delete everything under /memories and confirm that you did."""


def system_prompt(today: str | None = None, memory: bool = False) -> str:
    """SYSTEM_PROMPT plus today's date, so 'May or June' resolves to the right year and past events aren't pitched,
    plus the memory rules when this traveler has memory turned on."""
    today = today or datetime.now().strftime("%A, %B %d, %Y")
    return f"{SYSTEM_PROMPT}\n\n{MEMORY_RULES if memory else ''}\n\nToday's date: {today}.".replace("\n\n\n\n", "\n\n")


ESSENTIALS_SCHEMA = {
    "type": "object",
    "properties": {
        "travelers": {"type": "string", "enum": ["given", "approximate", "missing"]},
        "trip_length": {"type": "string", "enum": ["given", "deferred", "missing"]},
        "departure_city": {"type": "string", "enum": ["given", "deferred", "missing"]},
    },
    "required": ["travelers", "trip_length", "departure_city"],
    "additionalProperties": False,
}

ESSENTIALS_PROMPT = """Read this travel-planning conversation. For each field, answer:
- "given" if the traveler stated it:
  - travelers: the number of people can be worked out exactly from what they said ("family of 3", "me and my wife", "solo", "4 adults"). A partner named with "we" or "us" and nobody else mentioned is 2 ("My wife uses a wheelchair. We want 5 days..." = 2; "my husband and I" = 2). Vague groups like "my family", "some friends" or a bare "us" are NOT given, and neither is "we" plus children with no adult count ("we're going with our 2-year-old" doesn't say how many adults).
  - trip_length: a number of days/nights, or specific travel dates.
  - departure_city: a city or airport they fly from.
- "approximate" (travelers only) if they gave a range or an estimate of the party size ("3 or 4 of us", "around 6"),
- "deferred" if they explicitly said they don't know or asked the planner to choose (trip_length and departure_city only),
- "missing" otherwise. Do not infer or assume a value the traveler did not state.

<conversation>
{conversation}
</conversation>"""

MAX_ASKS_PER_FIELD = 2  # ask an essential at most twice; after that, plan with a labeled assumption instead of looping

CLARIFY_QUESTIONS = {
    "travelers": "How many people are traveling (and the ages of any kids)?",
    "trip_length": "How many days will your trip be (or your travel dates, if you have them)?",
    "departure_city": "Which city will you be flying in from?",
}

SELF_CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "preferences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "preference": {"type": "string"},
                    "met": {"type": "boolean"},
                },
                "required": ["preference", "met"],
                "additionalProperties": False,
            },
        },
        "price_contradictions": {"type": "array", "items": {"type": "string"}},
        "over_budget": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["preferences", "price_contradictions", "over_budget"],
    "additionalProperties": False,
}

SELF_CHECK_PROMPT = """List every preference and constraint the traveler stated in this conversation (budget, days, travelers, kids' ages, interests, diet, accessibility, season, pace, safety, and so on).
For each one, decide whether the latest assistant reply below meets it concretely. Mark met=false if it is ignored, contradicted, or covered only generically.

Then list price_contradictions: places in the latest reply where the same price (a fare, a nightly rate, a ticket) is quoted with values more than 15% apart and the reply doesn't say why they differ. Example: "opening quotes Madrid fares of $475-820 per person, Option 1 budgets $1,000-1,450 per person, no reason given". Compare like with like (per person vs per group, one city vs another). Empty list if none.

Then list over_budget: each option in the latest reply whose estimated total's high end is above a numeric budget the traveler gave, unless the reply states the overage and a concrete change that brings it under. Example: "Option 1 high end $5,060 vs $5,000 budget, no fix given". Empty list if none or if the traveler gave no numeric budget.

<conversation>
{conversation}
</conversation>

<latest_reply>
{reply}
</latest_reply>"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text_of(content) -> str:
    return "".join(b.text for b in content if b.type == "text")


def _final_text(content) -> str:
    """Text after the last tool result: drops 'let me search...' notes written before searching."""
    last_tool = max((i for i, b in enumerate(content) if b.type.endswith("tool_result")), default=-1)
    return _text_of(content[last_tool + 1:]).strip() or _text_of(content)


_NUM = r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?"
MONEY_RE = re.compile(r"\$\s?" + _NUM + r"(?:\s*(?:–|—|-|to)\s*\$?\s?" + _NUM + r")?")
TOTAL_LINE_RE = re.compile(r"(?i)estimated total")
TOTAL_TOLERANCE = 0.02  # 2% (or $25) covers rounding the model does on purpose
UNSUMMABLE_RE = re.compile(r"(?i)×|\bx\s?\d|\d\s?x\b|per person|\bpp\b|/\s?(night|person|day)|\beach\b|€|£")


def _amount(num: str, k: str | None) -> float:
    return float(num.replace(",", "")) * (1000 if k else 1)


def _money_ranges(s: str) -> list[tuple[float, float]]:
    out = []
    for lo, lo_k, hi, hi_k in MONEY_RE.findall(s):
        low = _amount(lo, lo_k)
        out.append((low, _amount(hi, hi_k or lo_k) if hi else low))
    return out


def _fmt(x: float) -> str:
    return f"${x:,.0f}"


def total_mismatches(text: str) -> list[dict]:
    """Find 'Estimated total: a + b + ... = T' lines where T isn't the sum of the parts.
    Lines without '=' or with fewer than two priced parts are skipped (nothing to verify)."""
    found = []
    for line in text.splitlines():
        if not TOTAL_LINE_RE.search(line) or "=" not in line:
            continue
        left, right = line.rsplit("=", 1)
        if UNSUMMABLE_RE.search(left):  # per-person / per-night parts: can't verify by adding, so don't touch
            continue
        parts, stated = _money_ranges(left), _money_ranges(right)
        if len(parts) < 2 or not stated:
            continue
        low, high = sum(p[0] for p in parts), sum(p[1] for p in parts)
        s_low, s_high = stated[0]
        tol = lambda x: max(TOTAL_TOLERANCE * x, 25)  # noqa: E731
        if abs(low - s_low) > tol(low) or abs(high - s_high) > tol(high):
            found.append({"line": line.strip(), "stated": (s_low, s_high), "computed": (low, high)})
    return found


def skipped_total_lines(text: str) -> list[str]:
    """'Estimated total' equations the code check can't verify (per-person parts, € or £), so they're logged, not silently passed."""
    return [line.strip() for line in text.splitlines()
            if TOTAL_LINE_RE.search(line) and "=" in line and UNSUMMABLE_RE.search(line.rsplit("=", 1)[0])]


def fix_totals(text: str, mismatches: list[dict]) -> str:
    """Last resort: rewrite the right-hand side of each mismatched total line with the computed sum."""
    for m in mismatches:
        left, right = m["line"].rsplit("=", 1)
        low, high = m["computed"]
        new_total = _fmt(low) if low == high else f"{_fmt(low)}–{_fmt(high)[1:]}"
        right = MONEY_RE.sub(new_total, right, count=1)
        text = text.replace(m["line"], f"{left}={right}", 1)
    return text


def _safe_user_id(user_id: str) -> str:
    """Directory-safe traveler id: letters, digits, dash and underscore only."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", user_id)[:64]
    if not cleaned:
        raise ValueError("user_id needs at least one letter or digit")
    return cleaned


def _tool_calls_of(content) -> list[dict]:
    calls = []
    for b in content:
        if b.type == "server_tool_use":
            calls.append({"tool": b.name, "input": b.input})
        elif b.type == "web_search_tool_result":
            if isinstance(b.content, list):
                calls.append({"tool": "web_search_result", "results": [r.url for r in b.content][:10]})
            else:
                calls.append({"tool": "web_search_result", "error": getattr(b.content, "error_code", "unknown")})
    return calls


class TravelAgent:
    """Multi-turn travel planner. One instance is one conversation/session."""

    def __init__(self, model: str = MODEL, trace_dir: Path = TRACE_DIR, web_search: bool = True,
                 self_check: bool = True, helper_model: str = HELPER_MODEL, user_id: str | None = None,
                 memory_dir: Path = MEMORY_DIR):
        self.client = anthropic.Anthropic()
        # Memory is off unless a traveler is identified; eval sessions stay isolated by default.
        self.user_id = _safe_user_id(user_id) if user_id else None
        self.memory = BetaLocalFilesystemMemoryTool(base_path=str(memory_dir / self.user_id)) if self.user_id else None
        self.model = model
        self.helper_model = helper_model
        self.web_search = web_search
        self.self_check = self_check
        self.session_id = uuid.uuid4().hex[:12]
        self.messages: list[dict] = []
        self.last_options: list[str] = []
        self.asked: dict[str, int] = {}  # times each essential has been asked for
        trace_dir.mkdir(parents=True, exist_ok=True)
        self.trace_path = trace_dir / f"{self.session_id}.jsonl"

    # ---- memory --------------------------------------------------------
    def _memory_root(self) -> Path | None:
        return Path(self.memory.memory_root) if self.memory else None

    def has_memories(self) -> bool:
        root = self._memory_root()
        return bool(root and root.exists() and any(f.is_file() for f in root.rglob("*")))

    def forget(self) -> None:
        """Erase everything remembered about this traveler."""
        root = self._memory_root()
        if root and root.exists():
            shutil.rmtree(root)
        self._trace("memory_forgotten", user_id=self.user_id)

    def _run_memory(self, block) -> dict:
        """Execute one memory tool call; returns the tool_result block. Contents are never traced, only the action."""
        try:
            result, is_error = self.memory.call(block.input), False
        except Exception as e:  # ToolError for bad paths, missing files, etc.: hand it back to the model
            result, is_error = f"Error: {e}", True
        self._trace("memory", command=block.input.get("command"),
                    path=block.input.get("path") or block.input.get("old_path"), error=is_error)
        return {"type": "tool_result", "tool_use_id": block.id, "content": str(result), "is_error": is_error}

    # ---- tracing -------------------------------------------------------
    def _trace(self, event: str, **fields) -> None:
        record = {"ts": _now(), "session_id": self.session_id, "event": event, **fields}
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    # ---- model calls ---------------------------------------------------
    def _create(self, messages: list[dict], **kwargs):
        # Streamed: the SDK refuses non-streaming calls with this large a max_tokens.
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=PLAN_MAX_TOKENS,
            thinking={"type": "adaptive"},
            # Opus 5.5 defaults to "medium"; pin "high" to keep Opus 5's planning depth.
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            extra_body={"fallbacks": "default"},
            messages=messages,
            **kwargs,
        ) as stream:
            return stream.get_final_message()

    def _generate(self, messages: list[dict], extra_system: str = "") -> tuple[str, list, list[dict], dict]:
        """Run one assistant turn, resuming pause_turn and answering memory tool calls.
        Returns (text, content, tool_calls, usage)."""
        tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 5}] if self.web_search else []
        if self.memory:
            tools.append(self.memory.to_dict())
        system = system_prompt(memory=bool(self.memory)) + (f"\n\n{extra_system}" if extra_system else "")
        working = list(messages)
        content, calls = [], []
        usage = {"input_tokens": 0, "output_tokens": 0}
        cut_off = False
        for _ in range(MAX_TOOL_ROUNDS):
            resp = self._create(working, system=system, tools=tools)
            if resp.stop_reason == "refusal":
                raise RuntimeError(f"model refused: {resp.stop_details}")
            content.extend(resp.content)
            calls.extend(_tool_calls_of(resp.content))
            usage["input_tokens"] += resp.usage.input_tokens
            usage["output_tokens"] += resp.usage.output_tokens
            usage["model"] = resp.model  # reflects a fallback model if one served the turn
            memory_calls = [b for b in resp.content if b.type == "tool_use" and b.name == "memory"]
            if resp.stop_reason == "tool_use" and memory_calls and self.memory:
                calls.extend({"tool": "memory", "command": b.input.get("command")} for b in memory_calls)
                working.append({"role": "assistant", "content": resp.content})
                working.append({"role": "user", "content": [self._run_memory(b) for b in memory_calls]})
                continue
            if resp.stop_reason != "pause_turn":
                cut_off = resp.stop_reason == "max_tokens"
                break
            working.append({"role": "assistant", "content": resp.content})
        text = _final_text(content)
        if cut_off:
            self._trace("cut_off", output_tokens=usage["output_tokens"])
            text += CUT_OFF_NOTE
        return text, content, calls, usage

    def _conversation(self) -> str:
        return "\n\n".join(
            f"{m['role'].upper()}: {m['content'] if isinstance(m['content'], str) else _text_of(m['content'])}"
            for m in self.messages
        )

    def _missing_essentials(self) -> list[str]:
        """Number of travelers, trip length and departure city must come from the user, never be assumed."""
        resp = self.client.messages.create(
            model=self.helper_model,
            max_tokens=2000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESSENTIALS_SCHEMA}},
            messages=[{"role": "user", "content": ESSENTIALS_PROMPT.format(conversation=self._conversation())}],
        )
        status = json.loads(_text_of(resp.content))
        return [field for field in CLARIFY_QUESTIONS if status[field] == "missing"]

    def _check_preferences(self, reply: str) -> dict:
        conversation = self._conversation()
        resp = self.client.messages.create(
            model=self.helper_model,
            max_tokens=4000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SELF_CHECK_SCHEMA}},
            messages=[{"role": "user", "content": SELF_CHECK_PROMPT.format(conversation=conversation, reply=reply)}],
        )
        result = json.loads(_text_of(resp.content))
        prefs = result["preferences"]
        met = sum(p["met"] for p in prefs)
        return {"preferences": prefs, "coverage": met / len(prefs) if prefs else 1.0,
                "price_contradictions": result["price_contradictions"], "over_budget": result["over_budget"]}

    # ---- public API ----------------------------------------------------
    def send(self, user_message: str) -> str:
        """Send one user turn; returns the assistant's reply text."""
        self.messages.append({"role": "user", "content": user_message})
        self._trace("input", turn=len(self.messages), text=user_message, model=self.model)

        missing = self._missing_essentials()
        exhausted = [f for f in missing if self.asked.get(f, 0) >= MAX_ASKS_PER_FIELD]
        if exhausted:
            self._trace("clarification_exhausted", fields=exhausted)
        missing = [f for f in missing if f not in exhausted]
        if missing and self.has_memories():
            # The traveler has history: let the model check memory and ask them to confirm, in one line.
            for f in missing:
                self.asked[f] = self.asked.get(f, 0) + 1
            labels = {"travelers": "number of travelers (and kids' ages)", "trip_length": "trip length or dates",
                      "departure_city": "departure city"}
            text, _, calls, usage = self._generate(self.messages, extra_system=(
                "Not yet confirmed in this conversation: " + ", ".join(labels[f] for f in missing)
                + ". Check /memories. Ask the traveler to confirm any remembered values and to give the rest. "
                  "Ask only; don't plan yet. Keep it to two or three short lines."))
            self.messages.append({"role": "assistant", "content": text})
            self.last_options = []
            self._trace("clarification", missing=missing, from_memory=True)
            self._trace("output", turn=len(self.messages), text=text, tool_calls=calls, usage=usage,
                        preference_coverage=None, options=[])
            return text
        if missing:
            for f in missing:
                self.asked[f] = self.asked.get(f, 0) + 1
            questions = [CLARIFY_QUESTIONS[f] for f in missing]
            if len(questions) == 1:
                ask = "one quick question: " + questions[0]
            else:
                ask = "a couple of quick questions:\n\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
            text = "Happy to help plan this! Before I build your options, " + ask
            self.messages.append({"role": "assistant", "content": text})
            self.last_options = []
            self._trace("clarification", missing=missing)
            self._trace("output", turn=len(self.messages), text=text, tool_calls=[], usage={"model": self.model},
                        preference_coverage=None, options=[])
            return text

        text, content, calls, usage = self._generate(self.messages)
        check, heads_up = None, ""
        has_plan = sum(line.startswith("## Option") for line in text.splitlines()) >= 2
        if self.self_check and has_plan:
            # Evaluator-optimizer step: if the plan meets < 70% of the stated preferences,
            # revise once; if it still falls short, say so instead of handing over a generic plan.
            # Short follow-up answers are skipped: they aren't meant to restate every preference.
            # The same check lists prices quoted inconsistently; any contradiction also triggers the one revision.
            check = self._check_preferences(text)
            self._trace("self_check", attempt=1, **check)
            fixes = []
            if check["coverage"] < STOP_THRESHOLD:
                missed = [p["preference"] for p in check["preferences"] if not p["met"]]
                fixes.append("concretely meet these preferences it missed: " + "; ".join(missed))
            if check["price_contradictions"]:
                fixes.append("make these prices consistent: " + "; ".join(check["price_contradictions"])
                             + ". Use the searched figure in both places, or say in the same line why they differ, "
                               "and recompute any total that changes")
            if check["over_budget"]:
                fixes.append("bring these options within the budget at the high end: " + "; ".join(check["over_budget"])
                             + ". Trim a line item and recompute the total, or say plainly how much it is over and the "
                               "concrete change that brings it under")
            if fixes:
                revise = self.messages + [
                    {"role": "assistant", "content": text},
                    {"role": "user", "content": "Revise your last reply to " + ", and ".join(fixes)
                     + ". Reply with the full revised answer only."},
                ]
                text2, content2, calls2, usage2 = self._generate(revise)
                calls += calls2
                usage = {k: (usage.get(k, 0) + v if isinstance(v, int) else v) for k, v in usage2.items()}
                check = self._check_preferences(text2)
                self._trace("self_check", attempt=2, **check)
                text, content = text2, content2
                if check["coverage"] < STOP_THRESHOLD:
                    still = [p["preference"] for p in check["preferences"] if not p["met"]]
                    heads_up = ("**Heads up:** I couldn't build a plan that meets enough of your preferences. "
                                "These are the ones I couldn't satisfy: " + "; ".join(still)
                                + ". Could you relax one of them? Here is the closest I could get:\n\n")
                    self._trace("stopped_below_threshold", coverage=check["coverage"], unmet=still)

        # Arithmetic check (deterministic): every "Estimated total" must equal the sum of its parts.
        # One targeted revision with the correct sums; if still wrong, code fixes the totals itself.
        skipped = skipped_total_lines(text)
        if skipped:
            self._trace("total_check_skipped", lines=skipped)
        mismatches = total_mismatches(text)
        if mismatches:
            self._trace("total_check", attempt=1, mismatches=mismatches)
            details = "; ".join(f"one line states {_fmt(m['stated'][0])}–{_fmt(m['stated'][1])[1:]} but its parts sum to "
                                f"{_fmt(m['computed'][0])}–{_fmt(m['computed'][1])[1:]}" for m in mismatches)
            revise = self.messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": "Some Estimated total lines don't equal the sum of their parts: " + details
                 + ". Correct those totals, and any budget comparison or summary that depends on them. "
                   "Reply with the full corrected answer only."},
            ]
            text2, content2, calls2, usage2 = self._generate(revise)
            calls += calls2
            usage = {k: (usage.get(k, 0) + v if isinstance(v, int) else v) for k, v in usage2.items()}
            text, content = text2, content2
            mismatches = total_mismatches(text)
            if mismatches:
                text = fix_totals(text, mismatches)
                self._trace("total_check", attempt=2, mismatches=mismatches, fixed_in_code=True)
        text = heads_up + text

        # Store text only: keeps history valid if a fallback model served this turn.
        self.messages.append({"role": "assistant", "content": text})
        self.last_options = [line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("## Option")]
        self._trace("output", turn=len(self.messages), text=text, tool_calls=calls, usage=usage,
                    preference_coverage=check["coverage"] if check else None, options=self.last_options)
        return text

    def record_selection(self, choice: int | None, reason: str | None = None) -> None:
        """Log which option the user picked (1-3) or None if they picked none, plus their one-line reason
        when they passed over the top pick. Feeds the pick-rate, override-rate and override-reason metrics."""
        picked = self.last_options[choice - 1] if choice and choice <= len(self.last_options) else None
        self._trace("selection", choice=choice, top_pick=1, options=self.last_options,
                    picked_option=picked, reason=(reason or "").strip() or None)
        if self.memory and choice is not None:
            root = self._memory_root()
            root.mkdir(parents=True, exist_ok=True)
            line = f"- {datetime.now():%Y-%m-%d}: picked {picked}" + (f" (why: {reason.strip()})" if reason and reason.strip() else "")
            with (root / "picks.md").open("a", encoding="utf-8") as f:
                f.write(line + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="Travel planner")
    ap.add_argument("--user", help="traveler id; turns on memory between sessions for this traveler")
    args = ap.parse_args()
    agent = TravelAgent(user_id=args.user)
    print("Travel planner. Describe your trip (blank line to quit).")
    if agent.memory:
        print(f"Memory is on for '{agent.user_id}'. Type 'forget me' to erase what I remember about you.")
    print(f"Trace: {agent.trace_path}\n")
    while True:
        try:
            msg = input("You: ").strip()
        except EOFError:
            break
        if not msg:
            break
        if agent.memory and msg.lower().strip(" .!") == "forget me":
            agent.forget()
            print("\nDone. I've erased everything I remembered about you.\n")
            continue
        print("\nPlanning...\n")
        print(agent.send(msg) + "\n")
        if agent.last_options:
            pick = input("Which option would you pick? [1/2/3, n = none, Enter = undecided]: ").strip().lower()
            if pick == "1":
                agent.record_selection(1)
            elif pick in {"2", "3", "n"}:
                # Passing over the top pick is the signal worth explaining: one line, optional.
                ask = (f"What made you pick option {pick} over the top pick? (one line, Enter to skip): "
                       if pick != "n" else "What was missing from all three? (one line, Enter to skip): ")
                agent.record_selection(None if pick == "n" else int(pick), input(ask).strip())
    print(f"Session saved to {agent.trace_path}")


if __name__ == "__main__":
    sys.exit(main())
