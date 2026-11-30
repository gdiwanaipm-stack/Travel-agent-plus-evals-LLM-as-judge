# Travel Agent + Independent Evals

```
agent/travel_agent.py   the agent: day-by-day itinerary, top 3 options, never books, traces every turn
evals/                  independent harness: never imports agent code; talks to a target through an adapter
  criteria.json         your pass/fail framework, as data
  cases.jsonl           12 two-turn cases (request + follow-up), each with a preference checklist
  graders.py            code checks (3 options, top pick, day-by-day, flights/hotel/activities, shoulder season, asks for missing details, ...)
  judge.py              LLM judge: relevance, tone, task completion, follow-up, per-preference coverage
  run_evals.py          runs cases -> results.jsonl, summary.json, report.md
  metrics.py            online metrics from traces: pick rate, override rate, completion, 70% stops
  tests/                offline tests (no API calls)
```

## Setup

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...      # or `ant auth login`
```

## Use the agent

```bash
python agent/travel_agent.py
```

After each plan it asks which option you'd pick. That answer feeds the pick-rate and override-rate metrics. Traces go to `traces/<session>.jsonl`.

## Run the evals

```bash
python -m pytest evals/tests -q                                                  # free, offline
python evals/run_evals.py --target python:agent/travel_agent.py:TravelAgent --limit 2   # smoke test
python evals/run_evals.py --target python:agent/travel_agent.py:TravelAgent             # full suite
python evals/run_evals.py --target https://your-agent/chat                             # any other agent over HTTP
python evals/run_evals.py --target ... --baseline evals/results/<prev>/summary.json     # regression compare
python evals/metrics.py traces/                                                         # online metrics
```

Any agent can be a target: either a Python class with `.send(str) -> str`, or an HTTP endpoint that takes `POST {"session_id","message"}` and returns `{"reply"}`.

## How a case is scored

**Pass** = every pass-when holds and no fail-when fires:

| Pass when | How it's measured |
|---|---|
| Good, detailed plan with options, friendly professional tone | judge: `detailed_plan_with_options` and `tone_friendly_professional` |
| Task completion | judge `task_completed`, plus code checks for 3 options and day-by-day |
| Follow-up answered in the opening lines | judge `followup_in_opening_lines` |

| Fail when | How it's measured |
|---|---|
| Request not completed | same as task completion above |
| Meets less than 40% of my criteria | share of checklist preferences the judge marks as met (computed in code) |
| Doesn't answer the follow-up | judge `followup_answered` |
| Generic answer (from the Failure definition) | judge `generic_answer` |

Relevance (1-5) is reported as the headline quality. The diagnostics (asking for missing details, shoulder season, flights/hotel/activities, conciseness, no booking claims) are reported but don't decide pass/fail.

**Two thresholds.** The agent's own self-check revises the plan when it meets less than 70% of preferences, and if it still can't reach 70%, it tells the user what it couldn't meet. The eval fails a case below 40%. Cases between 40% and 70% pass but are flagged as **at risk** in the report.

## Clarifying questions

If the traveler hasn't said how long the trip is or where they're flying from, the agent asks before planning instead of assuming. Budget and number of travelers are still assumed and stated. In the evals, a case can include a `clarify` answer: when the agent asks, the harness replies with it once, then continues with the scripted follow-up. Cases with full details check that the agent plans right away without asking unnecessary questions.

## Config

| Env var | Default |
|---|---|
| `TRAVEL_AGENT_MODEL` | `claude-opus-5-5` |
| `TRAVEL_AGENT_HELPER_MODEL` | `claude-sonnet-5-5` |
| `TRAVEL_EVAL_JUDGE_MODEL` | `claude-sonnet-5-5` |
| `TRAVEL_AGENT_TRACE_DIR` | `./traces` |

Both models use server-side refusal fallbacks (`fallbacks: "default"`).
