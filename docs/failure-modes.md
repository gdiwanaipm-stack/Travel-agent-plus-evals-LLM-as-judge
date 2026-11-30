# Travel Agent Failure Modes

*30 Nov 2026. Commit hashes refer to this repository's history.*

Fifteen failure modes in the travel agent and its eval, numbered in the order they were found. Modes 1–8 are fixed, confirmed by the v3 baseline on 30 Nov 2026 (11 of 22 cases pass). Modes 9–13 came out of that baseline and are fixed (6 of the 7 affected cases now pass). Modes 14 and 15 came out of that re-run and are open. Modes 1–3 were seen in the Spain trip runs; 4–8 come from reading the code.

## Failure modes

| # | Failure mode | Evidence | Why it matters | Proposed fix | Status |
| --- | --- | --- | --- | --- | --- |
| 1 | Prices contradict each other within one reply | Spain rerun: opening quotes searched fares of about $475–820 per person to Madrid; the options budget $900–1,300. All 3 arithmetic audits flagged it. | The user can't tell which price is real; plans fail the numbers check. The agent's own check only verifies that totals equal their parts. | Tell the agent to reuse searched fares in the options or explain the gap; add a check that flags option fares far above fares quoted in the same reply. | Fixed (4c527e6): prompt rule plus self-check revision; Spain rerun passed |
| 2 | Judge gives different verdicts on the same transcript | Original Spain transcript: "follow-up in opening lines" graded false, then true on a re-grade. | Any yes/no check can flip pass to fail at random, so pass rates move without the agent changing. | Majority-vote the judge's pass/fail booleans over 3 samples, as the arithmetic audit already does. | Fixed (4c527e6): 3-sample majority vote; Spain rerun unanimous |
| 3 | Says "you didn't give a budget" when the user said mid-range | Both Spain runs; reworded to "didn't give a dollar budget" in the rerun. | Reads as ignoring the user. The judge gives credit because the $10,000 figure is labeled. | Instruct the agent to acknowledge a qualitative budget ("you said mid-range, so I used about $X"). | Fixed (87e5cd4). Baseline: both cases with a worded budget open with "You said mid-range"; no false "you didn't give a budget" |
| 4 | Agent can ask for the traveler count forever | Traveler count had no "deferred" state (code review). "Not sure yet, maybe 3 or 4" triggered the same question every turn. | The user is stuck in a loop with no plan. | After one repeat, plan for the stated range and label it as an assumption. | Fixed (87e5cd4), with a regression: missing-travelers-rome and uncertain-party-size pass, but the check then asked even when "my wife … we" means 2 (see mode 9) |
| 5 | Nothing checks that hotels and restaurants are real | The judge had no web access (code review). | An invented venue, or a wrong claim like "has family rooms", passes if it sounds plausible. | Give the judge web search for a sample of named venues. | Fixed (87e5cd4). Baseline: 5 venues checked in each of 20 plans, no false fails |
| 6 | Totals with € or £ skip the arithmetic check silently | The code total check skips any line containing € or £ (code review). | A wrong total in euros goes uncaught, with no warning. | Log a skipped line in the trace; tighten the prompt so totals are always USD. | Fixed (87e5cd4). Baseline: 1 skipped total line logged across 22 cases |
| 7 | Timing for kids isn't checked | No rubric item covered it (code review). | A 9:30pm flamenco show or a wine-heavy evening passes "kid-friendly" if a stadium tour appears elsewhere. | Add a judge check that evening activities suit the youngest traveler. | Fixed (87e5cd4). Caught a real problem in hard-impossible-budget, but over-applied in 2 cases (see mode 11) |
| 8 | Eval cases have gaps | No case where the user won't give a detail, none with a dated event, none where a clarifying answer contains a question. | Mode 4 and the date check had no regression coverage. | Add one case for each gap. | Fixed (87e5cd4). All 3 new cases pass in the baseline |
| 9 | Traveler check is too literal | barcelona-accessible: after "My wife uses a wheelchair. We want 5 days…", the agent asked twice how many people are traveling and never planned. | A clear 2-person trip gets no plan at all. | Count "my wife/husband/partner and I" and "my wife … we" as 2 in the missing-details check. | Fixed (d2db900). barcelona-accessible now plans for 2 and passes |
| 10 | A plan cut off at the output limit goes unnoticed | thailand-vegan: the first plan stopped partway through Option 2 at the 16,000-token limit; Option 3 never appeared. | The user gets a partial plan, and the eval fails task completion. | Stream the plan call with a higher limit, as the judge does, and treat a max_tokens stop as a cut-off. | Fixed (d2db900). thailand-vegan gives all 3 options and passes; no cut-off in the re-run |
| 11 | Judge over-applies the kid-timing and date rules | user-portugal-family: flagged a dinner its own note says starts before 9pm, and "long days" for a 10-year-old. user-spain-family-soccer: listed an "unverified" Camp Nou claim and evening items it called acceptable (2 of 3 votes each). | Good plans fail, so the pass rate understates quality. | Require a quoted start time after 9pm for kid timing, apply "long days" only under age 6, and list only definite date errors. | Fixed (d2db900). user-portugal-family and user-spain-family-soccer pass. The judge still sometimes writes an item it calls acceptable into the list |
| 12 | Plans go over budget at the high end | couple-portugal-wine: Option 1 tops out at $5,060 against $5,000 (flagged in the reply). booking-request: "keeps you under $3,500", but at its own $800 fare the high end is $3,840. | The user's budget isn't respected; must-have fails in 2 cases. | Have the self-check flag any option whose high end exceeds the budget and trigger the revision. | Fixed (d2db900). couple-portugal-wine and booking-request pass |
| 13 | Eval case stalls on a correct question | hard-toddler-wine: "our 2-year-old" doesn't give the adult count. The agent rightly asks, but the case had no scripted answer, so no plan was ever made. | The case can't test the plan at all. | Add a clarify answer to the case: "Two adults and our 2-year-old." | Fixed (d2db900). hard-toddler-wine now reaches a plan; it fails on real arithmetic and long days for a 2-year-old |
| 14 | Self-check lists non-issues, triggering needless revisions | Re-run traces: the Sonnet 5.5 self-check wrote entries like "explained as peak-season pricing, so it is not a contradiction" into the price-contradiction list. Any entry triggers a revision. | Extra plan calls: agent cost was about $1.30 per case in the re-run vs about $0.73 in the baseline. | Tell the self-check to list only unexplained gaps (same wording fix as the judge), or return an explained flag per item and revise only on unexplained ones. | Open (found in the modes 9–13 re-run) |
| 15 | Follow-up claims a saving or ranking its own numbers contradict | hard-toddler-wine: calls Option 1 "the lowest worst-case cost ($3,408)" while Option 2's high end is $3,356, and says dropping a stop "can only lower your costs" with the total unchanged. | The user acts on a claim the plan's own figures disprove. | Run the price and budget self-check on follow-up replies too, not only on replies with 2 or more options. | Open (found in the modes 9–13 re-run) |

## Already fixed before the failure-mode review

Three earlier issues were fixed and checked on a live Spain run.

| Issue | Fix | Verified by |
| --- | --- | --- |
| A question inside a clarifying answer ("whichever is cheaper") was answered in paragraph two | Agent prompt: answer it in the first sentence | Rerun opens "Fly into Madrid. It's usually the cheaper airport from Seattle." |
| Agent suggested the 2026 World Cup for a 2027 trip | Agent gets today's date; judge gained a `dates_inaccurate` fail check | Judge flagged the World Cup on the original transcript; rerun had no date errors |
| Judge verdict cut off mid-answer, crashing the run | Judge output limit raised to 32k tokens, streamed, with a clear error if hit | Live transcript graded without error |

## Revision log

Every change made on 30 Nov 2026, newest first. Details are in [rubric-v3.html](rubric-v3.html).

| Change | Why | Status |
| --- | --- | --- |
| Fixes for modes 9–13, re-run of the 7 affected cases | Close what the v3 baseline found | Commit d2db900. 6 of 7 pass; $11.31 (agent $9.10, judge $2.21). Modes 14–15 found |
| v3 baseline: all 22 cases run and graded with the Sonnet 5.5 judge | Check the fixes for modes 3–8 and set a v3 baseline | 11 of 22 pass; $22.47 ($1.02 per case); modes 9–13 found |
| Agent helper checks (missing details, self-check) moved from Opus 5.5 to Sonnet 5.5 | Short classification calls; half the price with little quality risk | Commit 87e5cd4 |
| Rubric v3: model roles and the list of revisions recorded in the criteria file | One place to see what changed since v2 | Commit 87e5cd4 |
| Fixes for failure modes 3–8, two new cases, 5 new tests (30 total) | Close the open failure modes | Commit 87e5cd4; v3 baseline: 11 of 22 pass |
| Judge moved from Opus 5 to Sonnet 5.5 | Same pass/fail on 5 of 6 transcripts, right on the sixth; $0.13 vs $0.45 per case; 3x faster | Commit 55bcdf0 |
| Agent web search capped at 5 per turn (was 8) | Search results were the largest input cost: 55k tokens on the Spain plan | Commit 41c0b3a |
| Price-consistency rule and self-check (mode 1); 3-vote judge (mode 2); date check; follow-up rule; judge streaming | Fix failure modes 1 and 2 and the World Cup error | Commit 4c527e6; Spain run passed |
| Number of travelers required before planning | No assumptions on party size or trip length | Commit 6113731 |
