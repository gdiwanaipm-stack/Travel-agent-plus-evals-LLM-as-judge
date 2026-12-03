# Travel Agent + Evals

A travel-planning agent and an independent eval harness that grades it, built in collaboration with [Claude](https://claude.com/claude-code).

The agent turns a trip planning request from the user into a day-by-day itinerary with three options and a top recommended pick. It searches the web for current prices, asks for the details it needs instead of guessing, checks its own arithmetic, and never books anything. The eval harness never imports the agent's code: it talks to any agent through an adapter, runs scripted conversations, and grades each one with code checks plus a 3-vote LLM judge.

**Current results (rubric v3):** 17 of 22 cases pass after the latest fixes, up from 11 of 22 at the v3 baseline. A full run costs about $1 per case.

## Documents 

| Document | What's in it |
| --- | --- |
| [Spain family itinerary](docs/spain-family-itinerary.md) | Example prompt  output: a 7-day Madrid + Barcelona plan for a family of three |
| [Rubric v3](docs/rubricV3.md) | Pass/fail rules, which model does what and why, the Opus 5 vs Sonnet 5.5 LLM judge comparison, baseline and re-run results for comparison. |
| [Failure modes](docs/failure-modes.md) | 15 failure modes with evidence, fixes, status, and a revision log |
| [Thresholds and tradeoffs](docs/thresholds-and-tradeoffs.md) | Every limit in the agent and judge, and what each design choice gives up |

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
| Writes plans | `claude-opus-5-5`, high effort | Plan quality is the product. To control cost, web search was capped at 5 per turn instead of downgrading the model and to optimize token cost. |
| Agent helper checks | `claude-sonnet-5-5`, low effort | Short yes/no classification (missing details, self-check). Half the price of Opus 5.5 with little quality risk to the output. |
| **Eval judge** | `claude-sonnet-5-5`, 3 votes | On 6 saved transcripts it matched Opus 5's pass/fail on 5 and was right on the sixth, catching 2 real flaws Opus 5 missed. $0.13 vs $0.45 per case and 3x faster. **It's also a different model from the agent, so the agent isn't grading its own work.** |
| Arithmetic audit | `claude-sonnet-5-5`, 3 votes | Matched Opus 5 on all 6 comparison transcripts. The 5% tolerance is applied in code, not by the model. |
| Venue audit | `claude-sonnet-5-5` + web search | Checks up to 5 named hotels and restaurants per plan. Runs once to keep search costs near $0.09 per case. |

All calls use server-side refusal fallbacks (`fallbacks: "default"`). Override the models with the env vars under [Configuration](#configuration).

## Tradeoffs

The full list, with what each choice gives up, is in [thresholds and tradeoffs](docs/thresholds-and-tradeoffs.md).

**Agent:** it trades speed and some flexibility for plans that are grounded, correct and faithful to the request.
- **It asks before assuming.** No plan until it knows the number of travelers, trip length and departure city. That costs an extra turn, but a wrong party size breaks every price. Each detail is asked at most twice, then the agent plans on a labeled assumption so the user is never stuck in a loop.
- **The strong model goes where quality matters.** Plans run on Opus 5.5, and eval checks run on Sonnet 5.5. The cheaper checks are sometimes noisy: [failure mode 14](docs/failure-modes.md) is still open.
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
| v3 baseline, all 22 cases | 11 of 22 | **$22.47 **|
| Re-run of the 7 cases hit by failure modes 9–13 | 6 of 7 (suite now 17 of 22) | $11.31 |

Details per case are in the [rubric](docs/rubricV3.md) and the [failure modes](docs/failure-modes.md).

## Retrospective

### How failure modes shaped three versions of the rubric

Each rubric version came from reading what the previous one got wrong. Failures were written down with evidence first (a quote from a transcript or a trace event), then turned into a rule, then checked with a targeted re-run.

| Version | What prompted it | What changed | Result |
| --- | --- | --- | --- |
| **v1** | The original spec: a plan with 3 options, a follow-up answered, nothing generic | Yes/no per preference, fail below 40%, relevance 1–5, one Opus 5 judge | Every case scored 100% and 5/5. The judge wrote down real problems ("invented a budget the user never gave") that it had no way to score. |
| **v2** (12 Nov) | Five gaps in v1: problems the judge noticed but couldn't score, the agent's invented budget counted as the user's, a word count overruling the judge, a "best time" section the user didn't ask for, and no arithmetic check | Scores of 0–2 with the evidence written first; must-haves count double and any miss fails; audits for unlabeled assumptions, price labeling and arithmetic; fail line raised to 70%; follow-up length set per case; 4 hard cases | 5–6 of 8 pass, failing on real arithmetic and budget errors. One transcript still flipped between pass and fail across grades. |
| **v3** (30 Nov) | Failure modes 1–8 from the Spain trip and a code review: price contradictions (1), unstable verdicts (2), no venue check (5), no kid-timing check (7), missing cases (8), plus the 2026 World Cup pitched for a 2027 trip | 3 votes for every verdict (mode 2); new `dates_inaccurate`, `kid_timing` and `venue_unverified` checks (modes 5 and 7 and the World Cup); a required traveler count; 4 new cases (mode 8); judge moved to Sonnet 5.5 after a comparison | Baseline: 11 of 22 pass. |
| **v3, tightened** | Failure modes 9–13 from the v3 baseline: two agent bugs, the judge over-applying its new kid-timing and date rules (mode 11), budget overshoot, a stalled case | Kid timing needs a quoted start after 9pm; dates must be definitely wrong; over-budget self-check; case fixed | 6 of the 7 affected cases now pass, so the suite is at 17 of 22. |

### What worked well

- **Keeping the eval independent.** The harness reaches the agent only through an adapter, so the rubric could change without touching the agent. `--regrade` re-judged saved transcripts for a few dollars instead of re-running the agent, which made the rubric changes and the judge comparison cheap.
- **Evidence before fixes.** Every failure mode cites a transcript or trace event. That separated real agent defects from judge mistakes: in the v3 baseline, 6 failures were the agent's fault, 3 the judge's and 2 borderline, and each got a different fix.
- **Targeted re-runs.** After fixing modes 9–13, only the 7 affected cases were re-run ($11) instead of all 22 (about $22), and 6 of 7 passed.
- **Voting.** Three votes ended the flip-flopping verdicts. Several verdicts in the baseline split 2 to 1, and a single vote would have decided those at random.
- **Letting code do the arithmetic.** The agent's totals are checked and, if needed, fixed in code, and the judge's 5% tolerance is applied in code rather than left to the model. Totals now add up in every plan.
- **Matching the model to the job.** Opus 5.5 writes the plans; Sonnet 5.5 judges and checks. The Sonnet judge was both stricter and about 70% cheaper than the Opus 5 judge it replaced.
- **Small, specific prompt rules.** Giving the agent today's date fixed the wrong-year events, and requiring a direct pick fixed "neither city is clearly cheaper." Each one-line rule was verified on a live run.
- **The venue audit.** About 100 hotels and restaurants checked across 20 plans with no false fails.

### What didn't work well

- **Fixes caused regressions.** The rule against assuming the number of travelers was too literal at first: "My wife uses a wheelchair. We want…" got two questions and no plan. Every agent rule needs a test case that should pass, not only one that should fail.
- **New checks were too strict at first, twice.** v2's first assumption audit failed every case on routine defaults like economy class. v3's kid-timing and date checks failed good plans on items the judge itself called acceptable. A new check needs a calibration pass on known-good transcripts before it counts.
- **The cheaper helper model is noisy.** The Sonnet 5.5 self-check lists gaps the plan already explains, and each entry triggers a revision. Agent cost rose from about $0.73 to $1.30 per case (failure mode 14, still open).
- **The preference score stopped discriminating.** Mean coverage sits at 90–100%. The real signal comes from must-haves and audits, so the headline score says little on its own.
- **Prose claims slip past the arithmetic checks.** The agent checks its "Estimated total" lines, but not savings or rankings stated in sentences, and not follow-up replies at all (failure mode 15). Most remaining arithmetic failures are of this kind.
- **Silent cut-offs.** Both the judge (at first) and the agent (until mode 10) could hit their output limit without noticing. One crashed a run; the other shipped a half-finished plan.
- **Runs stopped when the API account ran out of credits,** twice: once on 13 Nov and once on 30 Nov. Cost estimates were also low more than once ($3–4 estimated vs about $6 actual for the judge comparison; $7–8 vs $11 for the re-run).
- **Small samples.** The judge switch rests on 6 transcripts, the suite has 22 cases, and each case ran once. Pass rates have no error bars yet, and the lower search cap (5 instead of 8) was never measured against plan quality.

## Artifacts and traces

The project produces three kinds of records, and each feeds the next: the agent writes **traces** as it runs, the harness writes **eval results** for every run, and the **docs** in `docs/` are written from both. Traces and results stay local (they're gitignored, since they hold full conversations); the docs are committed.

```mermaid
flowchart LR
    A["Agent turn"] -->|writes| T[("traces/&lt;session&gt;.jsonl")]
    H["Eval run"] -->|writes| R[("evals/results/&lt;run&gt;/<br/>results.jsonl · summary.json · report.md")]
    T --> M["metrics.py<br/>pick rate, override rate,<br/>completion, 70% stops"]
    T --> F["docs/failure-modes.md<br/>evidence for modes 10, 14"]
    R --> F
    R --> RG["--regrade: re-judge saved<br/>transcripts without the agent"]
    R --> BL["--baseline: compare runs"]
    R --> RB["docs/rubricV3.md<br/>baseline and re-run tables"]
    F --> X["Fixes"] --> H
```

### Traces

Every agent turn appends events to `traces/<session_id>.jsonl`, one JSON object per line with a timestamp and session id. Any agent that writes this schema can be measured; `metrics.py` never imports the agent.

| Event | Written when | Key fields |
| --- | --- | --- |
| `input` | A user message arrives | turn, text, model |
| `clarification` | The agent asks for missing details instead of planning | missing (travelers, trip_length, departure_city) |
| `clarification_exhausted` | A detail was already asked twice, so the agent plans anyway | fields |
| `self_check` | After a plan, before and after any revision | coverage, preferences met, price_contradictions, over_budget |
| `stopped_below_threshold` | The plan still meets under 70% after revising | coverage, unmet preferences |
| `total_check` / `total_check_skipped` | A total didn't match its parts, or couldn't be checked (€, per-person) | mismatches, fixed_in_code, lines |
| `cut_off` | The plan hit its output limit | output_tokens |
| `output` | The reply is sent | text, tool calls (searches and result URLs), token usage, model that served it, options |
| `selection` | The user says which option they'd pick | choice (1–3 or none), top_pick, picked_option, and a one-line reason when the top pick was passed over |
| `memory` / `memory_forgotten` | Claude reads or writes a traveler's memory, or the traveler says "forget me" (only with `--user`) | command (view, create, str_replace, insert, delete, rename), path, error. File contents are never traced. |

How the traces were used in this project:
- **Online metrics.** `python evals/metrics.py traces/` reports task completion, pick rate, top-pick acceptance, override rate, mean self-check coverage, 70% stops and searches per turn. It also groups the reasons travelers give for passing over the top pick by theme (cost, dates or season, pace, kids, place, food or wine, activities); a dominant theme shows what to fix in the top-pick logic. The Spain trip's "Option 1" choice was logged as a `selection` event.
- **Cost.** Token usage on `output` events gave the agent cost of each run ($0.73 per case in the baseline, $1.30 in the re-run).
- **Finding failures.** Failure mode 14 came from reading `self_check` events: the helper model listed gaps the plan had already explained, and each one triggered a revision. A missing `cut_off` event was how mode 10 went unnoticed.
- **Confirming fixes.** After the fixes, the traces showed 0 `cut_off` events, 0 `clarification_exhausted` events, and 1 `total_check_skipped` line across 22 cases.

### Eval results

Each run of `run_evals.py` writes a timestamped folder under `evals/results/`:
- **`results.jsonl`:** one record per case with the full transcript, the code checks, the judge's combined verdict with each of the 3 votes, audit findings, token usage and the pass/fail reasons.
- **`summary.json`:** pass rate, mean coverage, failure counts and the rubric version.
- **`report.md`:** a readable report with at-risk cases flagged.

These results let the eval change without re-running the agent. `--regrade results.jsonl` re-judges saved transcripts under the current rubric, which is how the Opus 5 vs Sonnet 5.5 judge comparison was run on the same 6 transcripts for about $3.50 in judge calls. `--baseline summary.json` compares a new run against an earlier one.

### Docs

The documents in `docs/` were written during the project from the traces and results above. They started as shared documents and a web page in Claude, and are kept here as Markdown and HTML.

| Document | Built from | Used for |
| --- | --- | --- |
| [Spain family itinerary](docs/spain-family-itinerary.md) | One agent conversation (its trace and the plan it returned) | An example of real output, turned into a readable itinerary |
| [Failure modes](docs/failure-modes.md) | Transcripts and judge verdicts in `results.jsonl`, `self_check` and `cut_off` trace events, code review | Tracking each defect from evidence to fix to verified status, with a revision log tied to commits |
| [Rubric v3](docs/rubricV3.md) | `criteria.json`, the judge comparison re-grades, the baseline and re-run `summary.json` and `results.jsonl` | The reference for how a case is graded, which model does what and why, and what each revision changed |
| [Thresholds and tradeoffs](docs/thresholds-and-tradeoffs.md) | The constants in `travel_agent.py`, `judge.py` and `criteria.json`, plus run results | Seeing every limit in one place, and what each design choice gives up |

## Repository layout

```
agent/
  travel_agent.py       the agent: clarify, plan, self-check, totals check, traces every turn
  test_totals.py        offline tests: totals check, clarify limits, cut-off handling, memory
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
python agent/travel_agent.py                 # no memory between sessions
python agent/travel_agent.py --user gayatri  # remembers this traveler between sessions
```

After each plan it asks which option you'd pick. If you choose anything other than the top pick (or none), it asks for a one-line reason, which you can skip. These answers feed the pick-rate, override-rate and override-reason metrics. Traces go to `traces/<session>.jsonl`.

## Memory between sessions

With `--user <id>`, the agent remembers a traveler from one session to the next using Claude's [memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool) (`memory_20250818`). Claude reads and writes its own notes; the agent's code carries out each file operation and keeps it inside that traveler's folder.

```mermaid
flowchart LR
    S1["Session 1<br/>Lisbon trip"] -->|"Claude writes"| M[("memory/&lt;user&gt;/memories/<br/>profile.md · trips.md · picks.md")]
    M -->|"Claude reads at the start"| S2["Session 2<br/>'Plan 4 days in Rome'"]
    S2 --> Q["'Last time you flew from Seattle<br/>with 2 adults and your son.<br/>Same this time?'"]
```

| File | Written by | Holds |
| --- | --- | --- |
| `profile.md` | Claude | Home airport, usual party (children by birth year, so ages stay right), budget style, interests, diet and accessibility needs |
| `trips.md` | Claude | One line per trip planned: destination, month and year, party, length, the option picked |
| `picks.md` | The agent's code | Each option the traveler chose and their one-line reason |

Rules Claude follows:
- **Reads memory first** in every conversation.
- **Saves only what the traveler said.** Never payment details, passport or ID numbers, or contact details.
- **Confirms before using a remembered fact.** Memory changes the question ("Same group and departure city as last time?"), never the need to ask. This keeps the agent's rule against assuming party size, dates or departure city.
- **What the traveler says now wins** over what's remembered, and the file is updated.
- **"Forget me" erases everything.** Type it in the CLI, or ask Claude in conversation.

Each traveler gets their own folder, `memory/<user_id>/memories/`, and a traveler ID can only contain letters, digits, dashes and underscores, so one traveler can't reach another's files. Paths outside `/memories` are refused. Memory is off without `--user`, so eval runs stay isolated. The `memory/` folder is gitignored.

**Tested live with two sessions:** session 1 (Lisbon in April, 2 adults and a 10-year-old from Seattle) saved the profile and the trip. In session 2, asked only "Plan a 4-day trip to Rome in October," Claude read its notes and opened with: "Last time you flew from Seattle (SEA) with 2 adults and your son, who's 10 now. Is it the same group and departure city this time?"

**Limits:** memory is stored as plain files on the machine running the agent, with no encryption or login. Children's ages and accessibility needs are personal data, so a shared deployment would need real accounts, access control and a retention policy. The evals don't grade memory yet; two-session cases (returning traveler, changed home city, "forget me", no leaks between travelers) are the next step.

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
| `TRAVEL_AGENT_MEMORY_DIR` | `./memory` (used only with `--user`) |

## Average token cost per run

Measured from the v3 baseline (22 cases, 39 agent replies) at list prices: Claude Opus 5.5 at $4 / $20 and Claude Sonnet 5.5 at $2 / $10 per million input / output tokens. Input tokens include the web search results the model reads.

### One prompt to the travel agent

One traveler message that gets a plan back (Opus 5.5, high effort):

| | Input tokens | Output tokens | Cost |
| --- | --- | --- | --- |
| **Average reply** | 58,700 | 8,800 | **$0.41** |
| Reply that triggers a revision (re-run average) | 82,500 | 12,000 | $0.57 |

- Each reply ran about 4 web searches. Search fees are billed separately and aren't included above.
- A clarifying question ("How many people are traveling?") costs almost nothing. Only the small missing-details check runs.
- The helper checks on Sonnet 5.5 (missing details, self-check) aren't in the traces. They're short, low-effort calls and add a few cents at most.

### One run of the LLM judge

One conversation graded (Sonnet 5.5):

| Check | Input tokens | Output tokens | Cost |
| --- | --- | --- | --- |
| Judge, 3 votes | 20,200 | 7,800 | $0.12 |
| Arithmetic audit, 3 votes | 12,900 | 6,200 | $0.09 |
| Venue audit, 1 pass with up to 5 searches | 38,700 | 1,100 | $0.09 |
| **Total per graded conversation** | **71,800** | **15,100** | **$0.30** |

A single judge vote averages about 6,700 input and 2,600 output tokens, or about $0.04.

### One eval case end to end

A case averages 1.8 agent replies plus one graded conversation:

| | Cost |
| --- | --- |
| Agent | $0.73 |
| Judge and audits | $0.30 |
| **Total per case** | **$1.02** |
|** Full suite, 22 cases | $22.47** |

The old Opus 5 judge cost $0.45 for its 3 votes, against $0.12 on Sonnet 5.5.

## Tips
Like context drift, be mindful of criteria/Eval drift which I noticed the agent do when it added additional failure modes.

## About this project

Designed and directed by Gayatri Diwan, built in collaboration with Claude in Claude Code. Prices in example plans are model estimates, not quotes.

## License

[MIT](LICENSE)
