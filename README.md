# Travel agent + Evals

A travel-planning agent and an independent eval harness that grades it, built in collaboration with [Claude](https://claude.com/claude-code).

The agent turns a trip request into a day-by-day itinerary with three options and a top pick. It searches the web for current prices, asks for the details it needs instead of guessing, checks its own arithmetic, and never books anything. The eval harness never imports the agent's code: it talks to any agent through an adapter, runs scripted conversations, and grades each one with code checks plus a 3-vote LLM judge.

**Current results (rubric v3):** 17 of 22 cases pass after the latest fixes, up from 11 of 22 at the v3 baseline. A full run costs about $1 per case.

## Documents

| Document | What's in it |
| --- | --- |
| [Rubric v3](docs/rubric-v3.html) | Pass/fail rules, which model does what and why, the Opus 5 vs Sonnet 5.5 judge comparison, baseline and re-run results. Open the file in a browser. |
| [Failure modes](docs/failure-modes.md) | 15 failure modes with evidence, fixes, status, and a revision log |
| [Thresholds and tradeoffs](docs/thresholds-and-tradeoffs.md) | Every limit in the agent and judge, and what each design choice gives up |
| [Spain family itinerary](docs/spain-family-itinerary.md) | Example output: a 7-day Madrid + Barcelona plan for a family of three |

## Architecture

The agent and the eval harness are separate programs. The harness reaches the agent only through an adapter (a Python class with `.send(str) -> str`, or an HTTP endpoint), so it can grade any agent.

```mermaid
flowchart LR
    subgraph Agent["agent/travel_agent.py"]
        direction TB
        E["Missing-details check<br/>Sonnet 5.5, low effort"]
        P["Plan writer<br/>Opus 5.5, high effort<br/>web search ≤ 5"]
        S["Self-check: preferences,<br/>price contradictions, budget<br/>Sonnet 5.5, low effort"]
        T["Totals check<br/>code, 2% tolerance"]
        E --> P --> S --> T
    end
    U(["Traveler"]) <--> Agent
    Agent --> TR[("traces/*.jsonl")]

    subgraph Harness["evals/"]
        direction TB
        C[("cases*.jsonl<br/>22 two-turn cases")]
        R["run_evals.py"]
        A["adapters.py<br/>python class or HTTP"]
        G["graders.py<br/>code checks"]
        J["judge.py<br/>Sonnet 5.5 × 3 votes"]
        N["Arithmetic audit<br/>Sonnet 5.5 × 3 votes"]
        V["Venue audit<br/>Sonnet 5.5 + web search"]
        D["decide()<br/>criteria.json rules"]
        O[("results.jsonl<br/>summary.json<br/>report.md")]
        C --> R --> A
        R --> G & J & N & V --> D --> O
    end
    A <--> Agent
    TR --> M["metrics.py<br/>pick rate, override rate"]
```

## Agent workflow

One turn of the agent, from the traveler's message to the reply. Each check revises the plan at most once.

```mermaid
flowchart TD
    A["Traveler message"] --> B{"Travelers, trip length,<br/>departure city known?"}
    B -- "No, asked fewer than 2 times" --> C["Ask for the missing details"]
    B -- "Yes, or asked twice already" --> D["Write plan: 3 options + top pick<br/>Opus 5.5, web search, streamed 64k"]
    D --> X{"Cut off at the<br/>length limit?"}
    X -- Yes --> X1["Log it and tell the user<br/>to ask for the rest"]
    X -- No --> E{"Plan with 2+ options?"}
    X1 --> E
    E -- No --> H
    E -- Yes --> F["Self-check: preferences met,<br/>price contradictions, over budget"]
    F --> G{"Coverage under 70%,<br/>contradictions or overage?"}
    G -- Yes --> G1["Revise once"] --> H
    G -- No --> H{"Every 'Estimated total'<br/>equals its parts?"}
    H -- No --> H1["Revise once; if still wrong,<br/>code rewrites the total"] --> I
    H -- Yes --> I["Reply + trace event"]
```

## Models used, and why

| Role | Model | Why |
| --- | --- | --- |
| Writes plans | `claude-opus-5-5`, high effort | Plan quality is the product. To control cost, web search was capped at 5 per turn instead of downgrading the model. |
| Agent helper checks | `claude-sonnet-5-5`, low effort | Short yes/no classification (missing details, self-check). Half the price of Opus 5.5 with little quality risk. |
| Eval judge | `claude-sonnet-5-5`, 3 votes | On 6 saved transcripts it matched Opus 5's pass/fail on 5 and was right on the sixth, catching 2 real flaws Opus missed. $0.13 vs $0.45 per case and 3x faster. It's also a different model from the agent, so the agent isn't grading its own work. |
| Arithmetic audit | `claude-sonnet-5-5`, 3 votes | Matched Opus 5 on all 6 comparison transcripts. The 5% tolerance is applied in code, not by the model. |
| Venue audit | `claude-sonnet-5-5` + web search | Checks up to 5 named hotels and restaurants per plan. Runs once to keep search costs near $0.09 per case. |

All calls use server-side refusal fallbacks (`fallbacks: "default"`). Override the models with the env vars under [Configuration](#configuration).

## Tradeoffs

The full list, with what each choice gives up, is in [thresholds and tradeoffs](docs/thresholds-and-tradeoffs.md).

**Agent:** it trades speed and some flexibility for plans that are grounded, correct and faithful to the request.
- **It asks before assuming.** No plan until it knows the number of travelers, trip length and departure city. That costs an extra turn, but a wrong party size breaks every price. Each detail is asked at most twice, then the agent plans on a labeled assumption so the user is never stuck in a loop.
- **The strong model goes where quality matters.** Plans run on Opus 5.5, and checks run on Sonnet 5.5. The cheaper checks are sometimes noisy: [failure mode 14](docs/failure-modes.md) is still open.
- **Revisions are bounded.** Each check revises at most once. A plan that still falls short ships with a "Heads up" instead of looping.
- **Code has the last word on totals.** If the model gets a total wrong twice, code rewrites it.

**Eval:** it is tuned to avoid false passes (a bad plan scored as good), and pays for that with some false fails and more spend.
- **3 votes per verdict.** This costs 3x, but a single vote flipped pass/fail on an identical transcript.
- **Any must-have below full marks fails the case.** A plan that misses the budget isn't usable, however good the rest is.
- **A shared 70% preference line** for the agent's revise step and the judge's fail line, so the two agree on what "good enough" means.
- **Tolerances instead of exact matches.** 5% for arithmetic, and a "material" test (more than about 10% cost impact) for assumptions, so rounding and routine defaults don't fail cases.

## Key thresholds

| | Agent | Eval judge |
| --- | --- | --- |
| Preference coverage | Revise below 70% | Fail below 70%, at risk below 85% |
| Arithmetic | 2% or $25 | 5% |
| Price contradiction | Over 15% apart, unexplained | Over 5% apart (arithmetic audit) |
| Required details | 3, asked at most twice each | Must-haves must score 2 of 2 |
| Votes | — | 3 for every verdict |
| Web search | 5 per turn | 5 per venue audit |

## Key thresholds analysis

How each threshold behaved in the v3 baseline (22 cases) and the re-run of the 7 affected cases. The main finding: the preference-coverage line almost never decides a case. Failures come from the must-have rule and the audits, and most audit failures are claims in the prose, not sums that don't add up.

| Threshold | What the runs showed | Verdict | Next step |
| --- | --- | --- | --- |
| Preference coverage, 70% (agent and judge) | Mean coverage was 90% in the baseline and 100% in the re-run. It failed only the 2 cases where the agent produced no plan at all, and those were agent bugs. | Too loose to discriminate on its own; works as a safety floor | Keep as a floor. Treat must-haves and audits as the real signal |
| Must-have must score 2 of 2 | Decided 3 baseline failures: two real budget overshoots ($5,060 vs $5,000; "under $3,500" that reached $3,840) and one borderline (an assumed budget not marked as changeable). | Strict but right on budgets | Keep. Watch for borderline wording calls |
| Arithmetic tolerance, 5% (judge) | The most common failure: 5 of 11 baseline failures. Almost all were claims in the prose (a saving that never reaches a total, an intro figure that doesn't match the options), not line items that miss their total. | Catches real errors the agent's checks miss | Keep 5%. Extend the agent's self-check to prose claims and follow-ups ([failure mode 15](docs/failure-modes.md)) |
| Totals, 2% or $25 (agent, code) | Lines summed correctly in every plan; the code fix-up rarely ran. | Works, but covers only the "Estimated total" lines | Keep; it can't see claims written in sentences |
| Price contradiction, 15% (agent self-check) | The Sonnet 5.5 self-check listed gaps the plan had already explained, and every entry triggers a revision. Agent cost rose from about $0.73 to $1.30 per case. | Misfires through noisy entries, not the 15% value | Tighten the self-check wording ([failure mode 14](docs/failure-modes.md)) |
| Over budget (agent self-check) | Added after the baseline; both over-budget cases passed in the re-run. | Works | Keep |
| Ask each detail at most 2 times | Never reached in 22 cases. The range rule ("3 or 4 of us") let uncertain-party-size plan on the first answer. | Loop guard; untested by real loops | Keep |
| Kid timing, 9pm (judge) | Baseline: fired in 3 cases, 1 real (long days for a 3-year-old) and 2 false. Re-run after requiring a quoted time: 0 false fails, and it still caught long days for a 2-year-old. | Fixed by requiring evidence | Keep the quoted-time rule |
| Judge votes, 3 | Split 2 to 1 on at least 3 verdicts in the baseline (arithmetic in uk-multicity-family; dates and kid timing in user-spain-family-soccer). A single vote would have decided those at random. | Earns its 3x cost | Keep |
| Venue audit, 1 pass, 5 venues | About 100 venues checked across 20 plans, 0 false fails, at about $0.09 per case. | Works; no case for 3 votes yet | Keep one pass; review any `venue_unverified` by hand |
| Plan output, 16k then 64k tokens | 16k cut 1 of 22 plans off mid-option. At 64k: 0 cut-offs in the re-run. | Fixed | Keep 64k, streamed |
| Web search, 5 per turn (was 8) | Not compared head to head. Baseline agent cost was about $0.73 per case at 5 searches. | Unmeasured | Compare 5 vs 8 on a few cases if plan quality drops |
| Judge output, 32k tokens | No truncated verdicts since the change. | Works | Keep |

## Results

| Run | Pass rate | Cost |
| --- | --- | --- |
| v3 baseline, all 22 cases | 11 of 22 | $22.47 |
| Re-run of the 7 cases hit by failure modes 9–13 | 6 of 7 (suite now 17 of 22) | $11.31 |

Details per case are in the [rubric](docs/rubric-v3.html) and the [failure modes](docs/failure-modes.md).

## Repository layout

```
agent/
  travel_agent.py       the agent: clarify, plan, self-check, totals check, traces every turn
  test_totals.py        offline tests for the totals check, clarify limits, cut-off handling
evals/
  criteria.json         pass/fail rules, thresholds, model roles (rubric v3)
  cases.jsonl           core two-turn cases
  cases_hard.jsonl      hard cases (impossible budget, toddler on a wine trip, ...)
  cases_user.jsonl      cases from real trip requests
  adapters.py           connects the harness to any agent (python class or HTTP)
  graders.py            code checks: 3 options, top pick, day-by-day, follow-up length
  judge.py              LLM judge, arithmetic audit, venue audit, vote combining
  run_evals.py          runs cases, writes results.jsonl, summary.json, report.md
  metrics.py            online metrics from traces: pick rate, override rate
  tests/                offline tests (no API calls)
docs/                   rubric, failure modes, thresholds and tradeoffs, example itinerary
```

## Setup

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=your-key       # or `ant auth login`
```

## Use the agent

```bash
python agent/travel_agent.py
```

After each plan it asks which option you'd pick. That answer feeds the pick-rate and override-rate metrics. Traces go to `traces/<session>.jsonl`.

## Run the evals

```bash
python -m pytest evals/tests agent/test_totals.py -q          # offline, free
python evals/run_evals.py --target python:agent/travel_agent.py:TravelAgent \
  --cases evals/cases.jsonl evals/cases_hard.jsonl evals/cases_user.jsonl   # full suite
python evals/run_evals.py --target ... --ids barcelona-accessible thailand-vegan   # selected cases
python evals/run_evals.py --regrade evals/results/<run>/results.jsonl --cases ...  # re-grade saved transcripts
python evals/run_evals.py --target https://your-agent/chat                          # any agent over HTTP
python evals/metrics.py traces/                                                     # online metrics
```

An HTTP target takes `POST {"session_id", "message"}` and returns `{"reply"}`.

## Configuration

| Env var | Default |
| --- | --- |
| `TRAVEL_AGENT_MODEL` | `claude-opus-5-5` |
| `TRAVEL_AGENT_HELPER_MODEL` | `claude-sonnet-5-5` |
| `TRAVEL_EVAL_JUDGE_MODEL` | `claude-sonnet-5-5` |
| `TRAVEL_EVAL_JUDGE_SAMPLES` | `3` |
| `TRAVEL_EVAL_VENUE_SEARCHES` | `5` (0 turns the venue audit off) |
| `TRAVEL_AGENT_TRACE_DIR` | `./traces` |

## About this project

Designed and directed by Gayatri Diwan, built in collaboration with Claude in Claude Code. Prices in example plans are model estimates, not quotes.

## License

[MIT](LICENSE)
