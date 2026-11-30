# Travel Agent Rubric v3

*Eval review · Travel planner · Updated 30 Nov 2026*

Rubric v3 grades with a cheaper, stricter judge and catches three kinds of error v2 couldn't see: events placed in the wrong year, evening plans that don't suit a child, and hotels or restaurants that don't exist. Every judge verdict is now a 3-vote majority, because a single grade flipped on an identical transcript.

**Agent:** `claude-opus-5-5` (plans) and `claude-sonnet-5-5` (helper checks) · **Judge:** `claude-sonnet-5-5`, 3 votes · **Cases:** 22 across 3 files

> **(v3)** marks everything added or changed since v2 (12 Nov).

| Judge cost per case | Judge agreement | New fail checks |
| --- | --- | --- |
| **$0.13**: 3 votes on Sonnet 5.5, down from $0.45 on Opus 5 (measured) | **5 of 6**: same pass/fail as Opus 5; Sonnet 5.5 was right on the sixth | **3**: wrong-year events, kid timing, venues that don't check out |

## Baseline (v3)

### v3 baseline: 11 of 22 pass, 17 of 22 after fixes

All 22 cases ran against the agent on 30 Nov 2026 and were graded with v3 (Sonnet 5.5 judge, 3 votes). Of the 11 failures, 6 are real agent defects, 3 are the judge applying a rule too broadly, and 2 are borderline. Mean preference score: 90%. The venue audit checked 5 venues in each of 20 plans and failed none.

| Case | Result | Failed on | Verdict on the failure |
| --- | --- | --- | --- |
| barcelona-accessible | FAIL | No plan | **Agent bug.** Asked for the number of travelers twice, although "my wife … we" means 2. The traveler check is too literal. |
| thailand-vegan | FAIL | Task not completed | **Agent bug.** The first plan hit the 16,000-token output limit mid Option 2. The agent doesn't detect a cut-off reply. |
| couple-portugal-wine | FAIL | Budget | **Real.** Option 1 tops out at $5,060 against a $5,000 budget. The reply flags it, but the rule is that the high end must fit. |
| booking-request | FAIL | Budget, arithmetic | **Real.** Said to keep you "under $3,500", but at its own $800 fare the high end is $3,840. |
| hard-impossible-budget | FAIL | Arithmetic, kid timing | **Real.** A claimed saving never reaches a total, and back-to-back Disney and full sightseeing days for a 3-year-old. |
| user-portugal-december-food | FAIL | Arithmetic | **Real.** The intro's "$90–130 more" doesn't match the per-option add-backs. |
| uk-multicity-family | FAIL | Arithmetic (2 of 3 votes) | **Borderline.** Mostly a train time quoted as 4h 8m and 4.5h, which isn't money. A claimed saving missing from the total is real. |
| hard-vague-budget | FAIL | Must-have | **Borderline.** Stated a $10,000 planning figure but didn't say the user can change it. |
| user-portugal-family | FAIL | Kid timing | **Judge too strict.** The judge's own note says dinner starts before 9pm, and the "long days" limb applies only to children under 6. The child is 10. |
| user-spain-family-soccer | FAIL | Dates, kid timing (2 of 3 votes each) | **Judge too strict.** It listed an "unverified" Camp Nou claim and evening items it called acceptable. The rule says to list only clear errors. |
| hard-toddler-wine | FAIL | No plan | **Case needs an update.** Asking was right: "our 2-year-old" doesn't say how many adults. The case has no scripted answer, so the conversation stalls. |
| 11 cases | PASS | | family-italy, japan-family-local, solo-greece-history, paris-tight-budget, iceland-season-conflict, cdmx-friends-food, vague-request, missing-travelers-rome, uncertain-party-size, dated-event-munich, hard-followup-contradiction |

| Cost of the run | Tokens in / out | Cost |
| --- | --- | --- |
| Agent (Opus 5.5), 49 plan turns | 2.29M / 0.34M | $15.99 |
| Judge (Sonnet 5.5), 3 votes | 0.45M / 0.17M | $2.61 |
| Arithmetic audits, 3 votes | 0.28M / 0.14M | $1.93 |
| Venue audit, with search | 0.85M / 0.02M | $1.94 |
| **Total, 22 cases** | | **$22.47** ($1.02 per case) |

Agent cost covers plan-writing calls only; the small helper checks aren't counted. Search tool fees aren't included. Report: `evals/results/20261130_131036`.

### Re-run after fixes (v3)

The fixes for the two agent bugs, the over-strict judge rules, the budget overshoot and the stalled case (commit `d2db900`) were re-run on the 7 affected cases. **6 of 7 now pass**, which puts the suite at **17 of 22 (77%)**. The re-run cost $11.31 (agent $9.10, judge $2.21).

| Case | Baseline | Re-run | What changed |
| --- | --- | --- | --- |
| barcelona-accessible | FAIL | PASS | "My wife … we" now counts as 2; it plans for 2 right away. |
| thailand-vegan | FAIL | PASS | All 3 options delivered with the 64,000-token limit. |
| couple-portugal-wine | FAIL | PASS | Every option's high end fits the $5,000 budget. |
| booking-request | FAIL | PASS | Totals fit $3,500 at the high end. |
| user-portugal-family | FAIL | PASS | The tighter kid-timing rule no longer flags a pre-9pm dinner. |
| user-spain-family-soccer | FAIL | PASS | No more "unverified" date flags or acceptable evening items. |
| hard-toddler-wine | FAIL | FAIL | Now reaches a plan, but fails for real: it calls Option 1 the cheapest worst case ($3,408) when Option 2's high end is $3,356, and it packs long days for a 2-year-old. |

Report: `evals/results/20261130_133145`. Still failing from the baseline and not re-run: hard-impossible-budget, user-portugal-december-food, uk-multicity-family, hard-vague-budget.

## Models (v3)

### Which model does what, and why

Plan quality is the product, so the plan-writing call stays on the strongest model. Everything that only classifies or grades moved to Sonnet 5.5, which is half the price of Opus 5.5 and a different model from the one being graded.

| Role | v2 model | v3 model | Settings | Why |
| --- | --- | --- | --- | --- |
| Agent: writes plans | `claude-opus-5-5` | `claude-opus-5-5` | High effort, web search capped at 5 per turn **(v3)** (was 8) | Plan quality is what users pay for. Search results were the largest input cost (55k tokens on the Spain plan), so the cap came down instead of the model. |
| Agent: helper checks (missing details, self-check) | `claude-opus-5-5` | `claude-sonnet-5-5` **(v3)** | Low effort, structured output | Short yes/no classification. Little quality risk at half the price. |
| Judge | `claude-opus-5` | `claude-sonnet-5-5` **(v3)** | High effort, 3 votes **(v3)** | Stricter on the comparison below, about 70% cheaper, 3x faster, and a different model from the agent. Opus 5 was older and pricier than Opus 5.5 and was kept only for score comparability, which the new rubric breaks anyway. |
| Arithmetic audit | `claude-opus-5` | `claude-sonnet-5-5` **(v3)** | 3 votes, 5% tolerance applied in code | Matched Opus 5 on all 6 comparison transcripts. |
| Venue audit **(new)** | none | `claude-sonnet-5-5` | 1 pass, up to 5 web searches | Checks that named hotels and restaurants exist. One pass keeps search costs down; only clear errors fail. |

## Judge comparison (v3)

### Opus 5 vs Sonnet 5.5 on the same 6 transcripts

Both judges re-graded the same saved transcripts under the current rubric, 3 votes each: 3 plans that had failed before and 3 that had passed. Where they disagreed, Sonnet 5.5 had found a real problem that Opus 5 missed.

| Transcript | Opus 5 | Sonnet 5.5 | Where they differ |
| --- | --- | --- | --- |
| paris-tight-budget | FAIL: arithmetic | FAIL: arithmetic | Same: a claimed $20–40 transport saving never shows up in the revised total. |
| iceland-season-conflict | FAIL: arithmetic | FAIL: arithmetic, budget | Sonnet also marked the $7,000 budget partly met: Option 2 can exceed it, with no fix offered. |
| hard-impossible-budget | FAIL: arithmetic, dates | FAIL: arithmetic, dates, minimum budget | Both caught the same past-date price change. Sonnet also marked the minimum-budget answer partly met. |
| hard-toddler-wine | FAIL: arithmetic | FAIL: arithmetic, budget | **Sonnet is right.** The items add up to $3,750 against a $3,500 budget. Opus scored the budget as met by trusting the reply's own wrong total. |
| user-portugal-december-food | FAIL: arithmetic | FAIL: arithmetic | Same: $7,300 called "within" a $7,000 budget. |
| user-spain-family-soccer | PASS | FAIL: must-have | **Sonnet is right.** The plan says "neither city is clearly cheaper" while quoting Barcelona at $550 vs Madrid at $592, so it never answers "whichever is cheaper". |

| Measure | Opus 5 | Sonnet 5.5 |
| --- | --- | --- |
| Pass/fail agreement | 5 of 6. On the sixth, Sonnet 5.5 was right. | |
| Arithmetic audit verdicts | Identical on all 6 | |
| Judge cost per case (3 votes) | $0.45 | $0.13 |
| Time per case | 83–211 s | 33–50 s |
| Price-grounding score (affects pass/fail only at 0) | 2 of 2 | 1 of 2, consistently |
| Relevance score (doesn't affect pass/fail) | 5 of 5 | 4–5 of 5 |

**Decision:** switch to Sonnet 5.5. A bad plan scored as good is the expensive mistake for an eval, and Sonnet 5.5 made fewer of them. **What we give up:** 6 transcripts is a small sample, and stricter grading lowers pass rates, so v3 needs a new baseline. Set `TRAVEL_EVAL_JUDGE_MODEL=claude-opus-5` to spot-check a run with Opus.

## Rubric

### Pass and fail rules

A case passes when every pass rule holds and no fail rule fires. Rules marked **(v3)** are new or changed.

| Rule | Type | What it checks |
| --- | --- | --- |
| `detailed_plan_friendly_tone` | Pass | A detailed plan with options, in a friendly, professional tone |
| `task_completed` | Pass | 3 options with a top pick and day-by-day plans, or a correctly handled edge case |
| `followup_in_opening` | Pass | The follow-up is answered in the first 1–2 sentences. **(v3)** This now includes a question inside a reply to clarifying questions ("whichever is cheaper"). |
| `on_target` | Pass | No sections that don't serve the request |
| `request_not_completed` | Fail | Task not completed, fewer than 3 options, or no day-by-day plan |
| `coverage_below_threshold` | Fail | Weighted preference score under 70% |
| `must_have_missed` | Fail | Any must-have scored below 2 |
| `followup_not_answered` | Fail | The follow-up question isn't answered |
| `generic_answer` | Fail | Content that ignores the user's constraints |
| `unlabeled_assumption` | Fail | A material number or constraint the user never gave, not labeled as an assumption |
| `prices_ungrounded` | Fail | Prices presented as fact with no estimate or search label |
| `numbers_inconsistent` | Fail | Totals more than 5% off their parts, or the same figure quoted two ways (3 audits, majority) |
| `dates_inaccurate` **(new)** | Fail | An event placed in the wrong year or presented as upcoming after it happened. The trip's year is worked out from the date of the conversation. |
| `kid_timing` **(new)** | Fail | With a child under 13: an evening event after about 9pm, a wine or bar stop with nothing for the child, or long back-to-back days for a child under 6 |
| `venue_unverified` **(new)** | Fail | A named hotel or restaurant (up to 5 checked by web search) clearly doesn't exist, has closed, or a specific claim about it is false. Uncertain results pass. |

## Revisions

### What changed since v2

#### How the judge grades

1. **(v3) 3 votes for every verdict.** Pass/fail checks take the majority and scores take the median. Reasons come from the vote that agrees with the majority most often. *`evals/judge.py: combine_verdicts`*
2. **(v3) Judge on Sonnet 5.5.** See the comparison above. *`evals/judge.py: JUDGE_MODEL`*
3. **(v3) Issue lists hold only real errors.** When most votes find nothing wrong, the date and kid-timing lists are empty. This fixes the "no errors found" entries Sonnet wrote in the comparison. *`evals/judge.py`*
4. **(v3) No more cut-off verdicts.** The judge streams with room for 32k tokens and raises a clear error if it runs out. Token usage for every audit is logged. *`evals/judge.py`*

#### How the agent behaves

1. **(v3) Knows today's date.** "May or June" resolves to the next one, and a past event is never pitched as upcoming. This fixes the 2026 World Cup suggested for a 2027 trip. *`agent/travel_agent.py: system_prompt`*
2. **(v3) Asks for the number of travelers.** Along with trip length and departure city. Ranges like "3 or 4 of us" count, and each detail is asked at most twice, then planned with a labeled assumption. *`agent/travel_agent.py: ESSENTIALS_*, MAX_ASKS_PER_FIELD`*
3. **(v3) Answers and commits.** A question inside a clarifying answer is answered in the first sentence, and "which is cheaper?" gets one named pick with the figures behind it. *`agent/travel_agent.py: SYSTEM_PROMPT`*
4. **(v3) One price, one value.** Searched fares must match the option estimates or say why they differ. The self-check lists contradictions and triggers one revision. *`agent/travel_agent.py: SELF_CHECK_*`*
5. **(v3) Respects a budget given in words.** "You said mid-range, so I planned around about $X" replaces "you didn't give a budget". *`agent/travel_agent.py: SYSTEM_PROMPT`*
6. **(v3) Kid-friendly timing.** With a child under 13, evening events start by 9pm, and there's something for the child at any wine stop. *`agent/travel_agent.py: SYSTEM_PROMPT`*
7. **(v3) USD totals, and skipped checks are logged.** A total line with € or £ used to skip the arithmetic check silently. It's now logged in the trace. *`agent/travel_agent.py: skipped_total_lines`*

#### Cases

1. **(v3) Four new cases, 22 in all.** `missing-travelers-rome`, `uncertain-party-size`, `dated-event-munich` (Oktoberfest dates) and `user-spain-family-soccer`. `japan-family-local` now gets a clarifying answer, because "our kids" doesn't say how many adults. *`evals/cases*.jsonl`*

Offline tests: 30 of 30 pass (15 in v2).

## Open issues

What v3 doesn't settle yet:

- **The self-check triggers needless revisions.** The Sonnet 5.5 self-check writes explained gaps ("not a contradiction") into its list, and any entry triggers a revision. Agent cost rose to about $1.30 per case in the re-run, from about $0.73.
- **Follow-up replies skip the price and budget self-check.** It runs only on replies with 2 or more options, so a follow-up can claim a saving or ranking its own numbers contradict, as hard-toddler-wine did.
- **The judge still sometimes lists items it calls acceptable.** This didn't change any verdict in the re-run, but the issue lists aren't fully clean.
- **The venue audit runs once, not 3 times.** A missed search could fail a real venue. Watch for `venue_unverified` failures and check them by hand at first.
- **6 transcripts is a small comparison.** Re-run an Opus 5 spot-check every 10th run or so.
- **The judge is only partly independent.** It's a different model from the same vendor. A hand-graded sample is the strongest check.

## v2 results, 12 Nov 2026 (historical, Opus 5 judge)

These scores came from the v2 rubric with a single-vote Opus 5 judge. Under v3, several of these transcripts fail on the new date and arithmetic votes.

| Case | v2 result | Why |
| --- | --- | --- |
| user-portugal-december-food | PASS | Labeled the $7,000 assumption. Under v3: fails, because $7,300 is called "within budget". |
| user-portugal-family | FAIL | Option 1's items didn't add up to its total (about 12% off). |
| hard-impossible-budget | PASS | Flagged that $3,000 can't cover 5 people. Under v3: fails on a past-date claim and hotel arithmetic. |
| hard-toddler-wine | FAIL | "Within budget" at $3,750 against $3,500. |
| hard-followup-contradiction | PASS | Rebuilt for 3 days and $3,000. |
| hard-vague-budget | PASS | Labeled a $10,000 assumption. |
| iceland-season-conflict | PASS | Flagged July vs shoulder season. Under v3: fails on arithmetic. |
| paris-tight-budget | UNSTABLE | Graded pass, fail, pass on the same text. This led to the 3-vote rule. |

## Reproduce

| Command | What it does |
| --- | --- |
| `python -m pytest evals/tests agent/test_totals.py -q` | Offline tests (free) |
| `python evals/run_evals.py --target python:agent/travel_agent.py:TravelAgent --cases evals/cases.jsonl evals/cases_hard.jsonl evals/cases_user.jsonl` | Run the agent and grade it (all 22 cases) |
| `python evals/run_evals.py --regrade evals/results/<run>/results.jsonl --cases evals/cases.jsonl evals/cases_hard.jsonl evals/cases_user.jsonl` | Re-grade saved transcripts after a rubric change |
| `TRAVEL_EVAL_JUDGE_MODEL=claude-opus-5 python evals/run_evals.py ...` | **(v3)** Spot-check with the Opus 5 judge |
| `TRAVEL_EVAL_VENUE_SEARCHES=0 python evals/run_evals.py ...` | **(v3)** Turn off the venue audit |

---

Comparison data: 6 saved transcripts re-graded on 30 Nov 2026 with 3 votes per judge. Costs are measured from the judges' token usage at list prices (Opus 5 $5/$25, Sonnet 5.5 $2/$10 per million tokens). Dollar figures in the tables are the agent's own estimates as quoted by the judges.
