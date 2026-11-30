# Travel Agent Thresholds and Tradeoffs

*30 Nov 2026. Values as of commit d2db900 in this repository.*

The agent has 14 hard limits and the eval judge has 15. The two share one number: a plan must meet 70% of the user's preferences, both for the agent's own revise step and for the judge's fail line.

## Agent thresholds

| Threshold | Value | What happens at the limit | Where |
| --- | --- | --- | --- |
| Preference coverage before revising | 70% | Below it, the agent revises once; if still below, it opens with a "Heads up" listing what it couldn't meet | `travel_agent.py` `STOP_THRESHOLD` |
| Revisions per turn | 1 per check (preferences/prices/budget, then totals) | After one revision, totals still wrong are fixed in code | `send()` |
| Price contradiction | Same price quoted more than 15% apart, no reason given | Triggers the one revision | `SELF_CHECK_PROMPT` |
| Over budget | An option's high end above a numeric budget, with no stated fix | Triggers the one revision | `SELF_CHECK_PROMPT` `over_budget` |
| Total vs sum of parts | 2% or $25, whichever is larger | Above it: one revision, then code rewrites the total | `TOTAL_TOLERANCE` |
| Times a required detail is asked | 2 per detail | Then it plans with a labeled assumption | `MAX_ASKS_PER_FIELD` |
| Required details | Number of travelers, trip length, departure city | Missing any one means a question, not a plan | `ESSENTIALS_SCHEMA` |
| Web searches per turn | 5 (was 8) | Searches stop; the plan uses what it found | `_generate` |
| Server pause resumes | 5 | The turn ends with what it has | `MAX_PAUSE_CONTINUATIONS` |
| Output tokens: plan | 64,000, streamed (was 16,000) | A cut-off reply is logged and tells the user to ask for the rest | `PLAN_MAX_TOKENS` |
| Output tokens: helper checks | 2,000 (details) and 4,000 (self-check) | Check would be cut off | `_missing_essentials`, `_check_preferences` |
| Effort | High for plans; low for helper checks | Sets thinking depth and token spend | `_create`, helpers |
| Options per plan | Exactly 3, one marked top pick | Fewer fails the eval | `SYSTEM_PROMPT` |
| Kid timing (child under 13) | Evening events start by 9pm; something for the child at wine stops | Prompt rule; the judge checks it | `SYSTEM_PROMPT` |

## Eval judge thresholds

A case passes only when every pass rule holds and none of these limits is crossed.

| Threshold | Value | What happens at the limit | Where |
| --- | --- | --- | --- |
| Preference coverage | 70% weighted score | Below it the case fails (`coverage_below_threshold`) | `criteria.json` `threshold` |
| At-risk band | 70–85% (15-point margin) | Passes, but flagged as at risk in the report | `criteria.json` `at_risk_margin` |
| Must-have score | Must be 2 of 2 | Any must-have at 0 or 1 fails the case | `criteria.json` `must_have_min_score` |
| Preference weights | Must-have 2, nice-to-have 1 | Must-haves count double in coverage | `run_evals.py` `normalize_preferences` |
| Preference scale | 0 missing, 1 generic, 2 concrete and correct | Evidence is written before the score | `JUDGE_PROMPT` |
| Judge votes | 3 (majority for pass/fail, median for scores) | Odd count, so no ties | `JUDGE_SAMPLES` |
| Arithmetic tolerance | 5% gap between total and parts | Over it fails (`numbers_inconsistent`); applied in code | `NUMBERS_TOLERANCE` |
| Arithmetic audits | 3, majority wins | | `NUMBERS_SAMPLES` |
| Material assumption | Would move the cost by more than about 10%, or change which options fit | Unlabeled material assumption fails the case | `JUDGE_PROMPT` |
| Price grounding | 0–2; fails only at 0 | 1 is allowed | `run_evals.py` `decide` |
| Relevance | 1–5; at most 4 if any section is off target | Informational only | `JUDGE_PROMPT` |
| Follow-up length | 400 words for short asks; no cap for detailed asks | Diagnostic only | `graders.py` `FOLLOWUP_MAX_WORDS` |
| Kid timing (child under 13) | A quoted start after 9pm; a wine stop with nothing for the child and no alternative; long days only under age 6 | Fails (`kid_timing`) | `JUDGE_PROMPT` |
| Venue audit | Up to 5 venues, 5 web searches, 1 pass | Fails only on clear not-found, closed or false claim | `VENUES_CHECKED`, `VENUE_SEARCHES` |
| Judge output tokens | 32,000 (judge), 16,000 (audits) | Raises a clear error instead of a cut-off verdict | `_grade_once`, `_numbers_once` |

## Agent tradeoffs

The agent trades speed and some flexibility for plans that are grounded, arithmetically correct and true to what the user asked.

| Decision | What we gain | What we give up | Why |
| --- | --- | --- | --- |
| Ask for travelers, trip length and departure city before planning | No invented party size or dates | An extra turn before the first plan | No assumptions on these; a wrong party size breaks every price |
| Ask each detail at most twice, accept ranges | No endless loop when the user doesn't know yet | The third reply plans on a labeled assumption | A loop gives the user nothing; a labeled range they can correct does |
| Plans on Opus 5.5 at high effort | Best plan quality | Highest cost per turn (about $0.50–0.75 measured) | The plan is the product |
| Helper checks on Sonnet 5.5 at low effort | Half the price on every check | Occasional wrong or noisy entries (see failure mode 14) | They only classify; they don't write anything the user reads |
| Web search capped at 5 (was 8) | Fewer input tokens (search results were 55k on the Spain plan) | Fewer sources per plan | Searches were the largest cost; 5 still covers flights, hotels and events |
| Revise at most once per check | Bounded cost and latency | A plan that still misses after one revision ships with a "Heads up" | A second revision rarely helps and doubles the cost |
| Code fixes totals the model gets wrong twice | Every total adds up | The fixed total may not match the prose around it | A wrong total is worse than a slightly awkward sentence |
| 15% price-contradiction bar | Catches real gaps like $475 vs $900 fares | Smaller gaps pass | Fares move by date and seat; a tighter bar would flag normal variation |
| 64,000-token streamed plan call | No more plans cut off mid-option | Longer worst-case latency and cost on very long replies | A partial plan is useless to the user |
| Exactly 3 options with a top pick | Easy to compare; feeds the pick-rate metric | Long replies | The original spec called for top 3 recommendations |
| Today's date in the prompt | Right year for months and events | The system prompt changes once a day, so it can be cached only within a day (the agent doesn't use caching yet) | The World Cup error showed the model assumes a past year |
| 9pm kid-timing rule | Evenings a 10-year-old can manage | Some late-night experiences are left out for families | It applies only when a child under 13 is traveling |

## Eval tradeoffs

The eval is tuned to avoid false passes (a bad plan scored as good), and pays for that with some false fails and more spend per case.

| Decision | What we gain | What we give up | Why |
| --- | --- | --- | --- |
| Judge on Sonnet 5.5 instead of Opus 5 | Caught 2 real flaws Opus missed; $0.13 vs $0.45 per case; 3x faster | Tested on only 6 transcripts; price-grounding and relevance scored one notch lower; old pass rates no longer comparable | A false pass is the costly eval mistake, and Sonnet made fewer of them |
| Judge model differs from the agent's | Less self-favoring grading | Same vendor, so only partly independent | Opus 5.5 would have been cheaper than Opus 5 but would grade its own work |
| 3 votes per verdict | Stable pass/fail (a single vote flipped on the same transcript) | 3x the judge cost | Unstable verdicts make pass rates meaningless |
| Venue audit runs once | Search cost stays near $0.09 per case | A missed search could fail a real venue | Only clear errors fail, and "unsure" passes; 0 false fails in 20 plans |
| 70% coverage fail line, same as the agent's | Judge and agent agree on what "good enough" means | Plans at 70–85% pass but are flagged at risk | A shared line makes agent and eval results comparable |
| Any must-have below 2 fails | Core asks (party, days, budget, city) can't be traded for extras | A plan strong everywhere else can fail on one item | A plan that misses the budget is not usable, however good the rest is |
| 5% arithmetic tolerance | Rounding passes, real errors fail | Gaps of 2–5% pass the judge though the agent itself fixes gaps over 2% | Intentional rounding showed up as noise at tighter settings |
| Material-assumption test (more than about 10% cost impact) | Routine defaults like economy class don't fail cases | Small unlabeled guesses pass | The first v2 run failed every case on trivial defaults |
| Price grounding fails only at 0 | Mostly labeled prices pass | Partly unlabeled prices pass with a 1 | Estimates are labeled once up front in most replies |
| Follow-up length is diagnostic only | Long, useful answers to detailed asks aren't punished | A rambling short answer doesn't fail by length alone | The judge's follow-up checks carry the verdict |
| Strict rubric needs a new baseline | Pass rates reflect real defects | Earlier v2 scores can't be compared with v3 | Stricter grading lowers pass rates without the agent getting worse |

Baseline check (all 22 cases, 30 Nov 2026): 11 pass. Two thresholds misfired: the kid-timing and date rules failed 2 plans on items the judge itself called acceptable or unverified, and the agent's old 16,000-token plan limit cut one plan off mid-option. Both were fixed in d2db900, and the re-run of the affected cases brought the suite to 17 of 22. The venue audit had no false fails in 20 plans. The baseline cost $22.47, or $1.02 per case.
