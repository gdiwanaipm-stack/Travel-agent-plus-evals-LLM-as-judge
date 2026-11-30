"""Online success metrics computed from agent traces (real user sessions).

Reads trace JSONL files (one per session) with events:
  {"event": "input" | "output" | "self_check" | "stopped_below_threshold" | "selection", ...}
  selection: {"choice": 1|2|3|null, "top_pick": 1, "picked_option": "Option 3: ...", "reason": "one line"|null}

Any agent that writes this trace schema can be measured; the agent's code is never imported.

    python evals/metrics.py traces/
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

# Themes for the one-line reason a traveler gives when passing over the top pick. A theme that dominates
# points at the top-pick logic: many "cost" overrides mean the top pick is too expensive for these travelers.
REASON_THEMES = {
    "cost": r"cheap|price|cost|budget|afford|sav(e|ing)|expensive|less money|\$",
    "dates_or_season": r"date|season|weather|month|time of year|crowd|holiday",
    "pace_or_length": r"pace|rushed|relax|too much|too many|slower|days|long|tiring",
    "kids_or_family": r"kid|child|son|daughter|family|toddler|baby",
    "place": r"city|beach|island|coast|countryside|location|area|neighbo|closer|nearer",
    "food_or_wine": r"food|wine|restaurant|eat|dining|tasting",
    "activities": r"activit|museum|hike|tour|sightsee|nightlife|soccer|stadium",
}


def reason_themes(reason: str) -> list[str]:
    text = reason.lower()
    found = [theme for theme, pattern in REASON_THEMES.items() if re.search(pattern, text)]
    return found or ["other"]


def load_sessions(trace_dir: Path) -> list[list[dict]]:
    sessions = []
    for path in sorted(trace_dir.glob("*.jsonl")):
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if events:
            sessions.append(events)
    return sessions


def compute(sessions: list[list[dict]]) -> dict:
    selections = [e for s in sessions for e in s if e["event"] == "selection"]
    picked = [e for e in selections if e["choice"] is not None]
    outputs = [e for s in sessions for e in s if e["event"] == "output"]
    coverages = [e["preference_coverage"] for e in outputs if e.get("preference_coverage") is not None]
    stopped = sum(1 for s in sessions if any(e["event"] == "stopped_below_threshold" for e in s))
    completed = sum(1 for s in sessions if any(e["event"] == "output" and e.get("options") for e in s))
    models = sorted({e.get("usage", {}).get("model") for e in outputs if e.get("usage", {}).get("model")})
    tool_calls = sum(len(e.get("tool_calls", [])) for e in outputs)

    def rate(a, b):
        return round(a / b, 3) if b else None

    return {
        "sessions": len(sessions),
        "task_completion_rate": rate(completed, len(sessions)),          # sessions that got an options plan
        "selection_prompts_answered": len(selections),
        "pick_rate": rate(len(picked), len(selections)),                 # user picked any recommended option
        "top_pick_acceptance": rate(sum(e["choice"] == e["top_pick"] for e in picked), len(selections)),
        "override_rate": rate(sum(e["choice"] != e["top_pick"] for e in picked), len(picked)),  # picked a non-top option
        "no_pick_rate": rate(len(selections) - len(picked), len(selections)),
        "mean_self_check_coverage": rate(sum(coverages), len(coverages)),
        "stopped_below_70pct_rate": rate(stopped, len(sessions)),
        "avg_tool_calls_per_turn": rate(tool_calls, len(outputs)),
        "models_used": models,
        "override_reasons": override_reasons(selections),
    }


def override_reasons(selections: list[dict]) -> dict:
    """Why travelers passed over the top pick (picked option 2/3, or none), from their one-line reasons."""
    passed_over = [e for e in selections if e["choice"] != e["top_pick"]]
    explained = [e for e in passed_over if e.get("reason")]
    themes = Counter(t for e in explained for t in reason_themes(e["reason"]))
    return {
        "passed_over_top_pick": len(passed_over),
        "with_reason": len(explained),
        "themes": dict(themes.most_common()),  # one reason can count toward several themes
        "picked_instead": dict(Counter(e.get("picked_option") or "none of the options" for e in passed_over)),
        "examples": [{"picked": e.get("picked_option") or "none", "reason": e["reason"]} for e in explained[-5:]],
    }


if __name__ == "__main__":
    trace_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "traces")
    print(json.dumps(compute(load_sessions(trace_dir)), indent=2))
