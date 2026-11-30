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



def test_skipped_total_lines_logs_euro_and_per_person():
    from travel_agent import skipped_total_lines
    text = ("**Estimated total:** flights \u20ac900 + hotel \u20ac600 = \u20ac1,500\n"
            "**Estimated total:** flights $900 + hotel $600 = $1,500")
    assert skipped_total_lines(text) == ["**Estimated total:** flights \u20ac900 + hotel \u20ac600 = \u20ac1,500"]


def test_essential_asked_at_most_twice(tmp_path):
    from travel_agent import TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, self_check=False)
    agent._missing_essentials = lambda: ["travelers"]
    agent._generate = lambda messages: ("Here is a plan for 3-4 travelers (assumed).", [], [], {})
    first, second, third = (agent.send(m) for m in ("Plan Chicago", "not sure", "still not sure"))
    assert "How many people" in first and "How many people" in second
    assert third.startswith("Here is a plan")



def test_cut_off_plan_gets_a_note(tmp_path):
    from types import SimpleNamespace
    from travel_agent import CUT_OFF_NOTE, TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, self_check=False, web_search=False)
    block = SimpleNamespace(type="text", text="## Option 1 \u2014 Top pick: Bangkok\n## Option 2: Chiang")
    agent._create = lambda messages, **kw: SimpleNamespace(
        stop_reason="max_tokens", content=[block], model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=10, output_tokens=64000))
    text, *_ = agent._generate([{"role": "user", "content": "plan"}])
    assert text.endswith(CUT_OFF_NOTE)
    assert '"cut_off"' in agent.trace_path.read_text(encoding="utf-8")


def test_partner_plus_we_counts_as_two_in_prompt():
    from travel_agent import ESSENTIALS_PROMPT
    assert "My wife uses a wheelchair. We want 5 days" in ESSENTIALS_PROMPT
    assert "our 2-year-old" in ESSENTIALS_PROMPT  # children with no adult count stay unknown



def test_selection_logs_picked_option_and_reason(tmp_path):
    import json
    from travel_agent import TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, self_check=False)
    agent.last_options = ["Option 1 \u2014 Top pick: Madrid + Barcelona", "Option 2: Barcelona base", "Option 3: Madrid + Seville"]
    agent.record_selection(3, "  Cheaper and we only have a week  ")
    event = json.loads(agent.trace_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["picked_option"] == "Option 3: Madrid + Seville"
    assert event["reason"] == "Cheaper and we only have a week"
    agent.record_selection(1)
    event = json.loads(agent.trace_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["reason"] is None



def _resp(stop, blocks):
    from types import SimpleNamespace
    return SimpleNamespace(stop_reason=stop, content=blocks, model="claude-opus-5-5",
                           usage=SimpleNamespace(input_tokens=5, output_tokens=5))


def test_memory_tool_calls_run_and_persist_per_user(tmp_path):
    from types import SimpleNamespace
    from travel_agent import TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, memory_dir=tmp_path / "mem", user_id="gd", web_search=False)
    call = SimpleNamespace(type="tool_use", name="memory", id="tu1",
                           input={"command": "create", "path": "/memories/profile.md", "file_text": "Home: Seattle\n"})
    replies = iter([_resp("tool_use", [call]), _resp("end_turn", [SimpleNamespace(type="text", text="Saved.")])])
    sent = []
    agent._create = lambda messages, **kw: (sent.append(messages), next(replies))[1]
    text, *_ = agent._generate([{"role": "user", "content": "I fly from Seattle"}])
    assert text == "Saved."
    assert (tmp_path / "mem" / "gd" / "memories" / "profile.md").read_text(encoding="utf-8") == "Home: Seattle\n"
    assert sent[1][-1]["content"][0]["tool_use_id"] == "tu1"  # result returned to the model
    assert agent.has_memories()
    other = TravelAgent(trace_dir=tmp_path, memory_dir=tmp_path / "mem", user_id="someone-else")
    assert not other.has_memories()  # one traveler never sees another's files
    trace = agent.trace_path.read_text(encoding="utf-8")
    assert '"memory"' in trace and "Seattle" not in trace  # actions are traced, contents are not
    agent.forget()
    assert not agent.has_memories()


def test_memory_errors_go_back_to_the_model(tmp_path):
    from types import SimpleNamespace
    from travel_agent import TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, memory_dir=tmp_path / "mem", user_id="gd")
    bad = SimpleNamespace(type="tool_use", name="memory", id="tu2", input={"command": "view", "path": "/etc/passwd"})
    result = agent._run_memory(bad)
    assert result["is_error"] and result["tool_use_id"] == "tu2"


def test_memory_off_without_user_and_rules_only_when_on(tmp_path):
    from travel_agent import TravelAgent, system_prompt, _safe_user_id
    assert TravelAgent(trace_dir=tmp_path).memory is None
    assert "/memories" not in system_prompt() and "/memories" in system_prompt(memory=True)
    assert _safe_user_id("../../etc") == "etc"


def test_selection_is_remembered(tmp_path):
    from travel_agent import TravelAgent
    agent = TravelAgent(trace_dir=tmp_path, memory_dir=tmp_path / "mem", user_id="gd")
    agent.last_options = ["Option 1 \u2014 Top pick: Madrid + Barcelona", "Option 2: Barcelona base"]
    agent.record_selection(2, "less packing")
    picks = (tmp_path / "mem" / "gd" / "memories" / "picks.md").read_text(encoding="utf-8")
    assert "Option 2: Barcelona base" in picks and "less packing" in picks
