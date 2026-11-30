"""Run the travel-agent eval suite against any target.

Examples:
    python evals/run_evals.py --target python:agent/travel_agent.py:TravelAgent
    python evals/run_evals.py --target http://localhost:8000/chat --limit 3
    python evals/run_evals.py --target ... --baseline evals/results/20261110_1200/summary.json

Writes evals/results/<timestamp>/{results.jsonl, summary.json, report.md}.
"""

import argparse
import json
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapters import load_target  # noqa: E402
from graders import check_followup, check_plan, is_clarifying  # noqa: E402

HERE = Path(__file__).resolve().parent
CRITERIA = json.loads((HERE / "criteria.json").read_text(encoding="utf-8"))
COVERAGE_FAIL = next(f["threshold"] for f in CRITERIA["fail_when"] if f["id"] == "coverage_below_threshold")
AT_RISK_TOP = COVERAGE_FAIL + CRITERIA["at_risk_margin"]


def normalize_preferences(prefs: list) -> list[dict]:
    """Case preferences may be plain strings or {"p": text, "must": bool, "weight": n}.
    Must-haves default to weight 2, everything else to weight 1."""
    out = []
    for p in prefs:
        if isinstance(p, str):
            p = {"p": p}
        must = bool(p.get("must", False))
        out.append({"text": p["p"], "must": must, "weight": p.get("weight", 2 if must else 1)})
    return out


def load_cases(paths: list[Path], ids: list[str] | None, tags: list[str] | None, limit: int | None) -> list[dict]:
    cases = [json.loads(line) for path in paths
             for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if ids:
        cases = [c for c in cases if c["id"] in ids]
    if tags:
        cases = [c for c in cases if set(tags) & set(c["tags"])]
    return cases[:limit] if limit else cases


def decide(plan: dict, judge: dict) -> dict:
    """Apply the user's pass/fail framework. Pass = every pass-when holds and no fail-when fires."""
    fail = []
    if not (judge["task_completed"] and plan["three_options"] and plan["day_by_day"]):
        fail.append("request_not_completed")
    if judge["coverage"] < COVERAGE_FAIL:
        fail.append("coverage_below_threshold")
    if judge.get("must_missed"):
        fail.append("must_have_missed")
    if not judge["followup_answered"]:
        fail.append("followup_not_answered")
    if judge["generic_answer"]:
        fail.append("generic_answer")
    if any(a.get("material", True) and not a["labeled"] for a in judge.get("assumptions", [])):
        fail.append("unlabeled_assumption")
    if judge.get("price_grounding", 2) == 0:
        fail.append("prices_ungrounded")
    if not judge.get("numbers_consistent", True):
        fail.append("numbers_inconsistent")
    if not judge.get("dates_accurate", True):
        fail.append("dates_inaccurate")
    if not judge.get("kid_timing_ok", True):
        fail.append("kid_timing")
    if not judge.get("venues_ok", True):
        fail.append("venue_unverified")

    pass_when = {
        "detailed_plan_friendly_tone": judge["detailed_plan_with_options"] and judge["tone_friendly_professional"],
        "task_completed": "request_not_completed" not in fail,
        "followup_in_opening": judge["followup_answered"] and judge["followup_in_opening_lines"],
        "on_target": not judge.get("off_target_content", False),
    }
    unmet = [k for k, ok in pass_when.items() if not ok]
    passed = not fail and not unmet
    return {
        "passed": passed,
        "fail_reasons": fail,
        "unmet_pass_criteria": unmet,
        "at_risk": passed and judge["coverage"] < AT_RISK_TOP,  # passed, but within the margin above the floor
    }


def run_case(case: dict, target, judge) -> dict:
    started = time.time()
    record = {"id": case["id"], "tags": case["tags"]}
    try:
        send, session_id = target.new_session()
        turns, asked = [], False
        for msg in case["turns"]:
            turns.append((msg, send(msg)))
            # If the agent asks for missing details, answer once from the case, then continue the script.
            if not asked and is_clarifying(turns[-1][1]):
                asked = True
                if case.get("clarify"):
                    turns.append((case["clarify"], send(case["clarify"])))
        record["session_id"] = session_id
        record["turns"] = [{"user": u, "assistant": a} for u, a in turns]

        # Plan checks: positive checks pass if any reply satisfies them (a plan may arrive in turn 2,
        # e.g. after clarification); the no-booking check must hold on every reply.
        per_turn = [check_plan(a, case.get("days")) for _, a in turns]
        plan = {k: any(p[k] for p in per_turn) for k in per_turn[0] if not k.startswith("_")}
        plan["no_booking_claims"] = all(p["no_booking_claims"] for p in per_turn)
        plan["_detail"] = [p["_detail"] for p in per_turn]
        follow = check_followup(turns[-1][1], case.get("followup_expects", "short"))
        record["checks"] = {**plan, "followup_length_ok": follow["followup_length_ok"],
                            "_followup_detail": follow["_detail"]}
        if case.get("clarify"):
            record["checks"]["asks_missing_essentials"] = asked
        else:
            record["checks"]["no_unneeded_questions"] = not asked

        if judge:
            verdict = judge.grade(turns, normalize_preferences(case["preferences"]))
            record["judge"] = verdict
            record.update(decide(plan, verdict))
    except Exception as e:  # keep the suite running; an errored case counts as a fail
        record["error"] = f"{type(e).__name__}: {e}"
        record["traceback"] = traceback.format_exc()
        record["passed"] = False
        record["fail_reasons"] = ["error"]
    record["seconds"] = round(time.time() - started, 1)
    return record


def regrade_case(case: dict, saved: dict, judge) -> dict:
    """Re-judge a saved transcript with the current rubric; code checks are reused from the saved run
    except the follow-up length check, which depends on the case's current followup_expects."""
    started = time.time()
    record = {k: saved[k] for k in ("id", "tags", "session_id", "turns", "checks") if k in saved}
    record["tags"] = case["tags"]
    try:
        turns = [(t["user"], t["assistant"]) for t in saved["turns"]]
        follow = check_followup(turns[-1][1], case.get("followup_expects", "short"))
        record["checks"]["followup_length_ok"] = follow["followup_length_ok"]
        # Judge dates against the day the conversation happened, if the saved record has it.
        verdict = judge.grade(turns, normalize_preferences(case["preferences"]), today=saved.get("date"))
        record["judge"] = verdict
        record.update(decide(record["checks"], verdict))
    except Exception as e:
        record.update(error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(),
                      passed=False, fail_reasons=["error"])
    record["seconds"] = round(time.time() - started, 1)
    return record


def summarize(results: list[dict], target_name: str, judge_model: str | None) -> dict:
    n = len(results)
    graded = [r for r in results if "judge" in r]
    diag_keys = list(CRITERIA["diagnostics"])

    def rate(xs):
        return round(sum(xs) / len(xs), 3) if xs else None

    fail_counts = {}
    for r in results:
        for reason in r.get("fail_reasons", []):
            fail_counts[reason] = fail_counts.get(reason, 0) + 1
    return {
        "target": target_name,
        "judge_model": judge_model,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "cases": n,
        "pass_rate": rate([r.get("passed", False) for r in results]) if graded else None,
        "mean_coverage": rate([r["judge"]["coverage"] for r in graded]),
        "mean_relevance": rate([r["judge"]["relevance_score"] for r in graded]),
        "mean_price_grounding": rate([r["judge"].get("price_grounding", 0) for r in graded]),
        "rubric_version": CRITERIA.get("version", 1),
        "at_risk_cases": [r["id"] for r in results if r.get("at_risk")],
        "fail_reason_counts": fail_counts,
        "diagnostics": {k: rate([r["checks"][k] for r in results if k in r.get("checks", {})]) for k in diag_keys},
        "errors": [r["id"] for r in results if "error" in r],
        "per_case": {r["id"]: r.get("passed") for r in results},
    }


def render_report(summary: dict, results: list[dict], baseline: dict | None) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    lines = [f"# Travel agent eval report", "",
             f"- Target: `{summary['target']}`", f"- Judge: `{summary['judge_model']}`",
             f"- Run: {summary['timestamp']}", f"- Cases: {summary['cases']}", ""]
    headline = f"**Pass rate: {pct(summary['pass_rate'])}** · mean preference coverage {pct(summary['mean_coverage'])} · mean relevance {summary['mean_relevance'] or 'n/a'}/5"
    if baseline and baseline.get("pass_rate") is not None and summary["pass_rate"] is not None:
        delta = summary["pass_rate"] - baseline["pass_rate"]
        headline += f" · vs baseline {pct(baseline['pass_rate'])} ({delta:+.0%})"
    lines += [headline, ""]

    if summary["fail_reason_counts"]:
        lines += ["## Fail reasons", "", "| Reason | Cases |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in sorted(summary["fail_reason_counts"].items(), key=lambda kv: -kv[1])]
        lines.append("")
    if summary["at_risk_cases"]:
        lines += [f"**At risk (passed with score {COVERAGE_FAIL:.0%}–{AT_RISK_TOP:.0%}):** {', '.join(summary['at_risk_cases'])}", ""]

    lines += ["## Diagnostics (non-gating)", "", "| Check | Rate |", "|---|---|"]
    lines += [f"| {CRITERIA['diagnostics'][k]} | {pct(v)} |" for k, v in summary["diagnostics"].items()]
    lines.append("")

    lines += ["## Per case", "",
              "| Case | Result | Score | Must-haves | Relevance | Grounding | Fail reasons / unmet |",
              "|---|---|---|---|---|---|---|"]
    for r in results:
        j = r.get("judge", {})
        res = "ERROR" if "error" in r else ("PASS" if r.get("passed") else "FAIL")
        if baseline and r["id"] in baseline.get("per_case", {}) and baseline["per_case"][r["id"]] != r.get("passed"):
            res += " (changed)"
        why = ", ".join(r.get("fail_reasons", []) + r.get("unmet_pass_criteria", [])) or r.get("error", "")
        cov = pct(j.get("coverage")) if j else "n/a"
        musts = [p for p in j.get("preferences", []) if p.get("must")]
        must_cell = f"{sum(p['score'] == 2 for p in musts)}/{len(musts)}" if musts else "n/a"
        lines.append(f"| {r['id']} | {res} | {cov} | {must_cell} | {j.get('relevance_score', 'n/a')} "
                     f"| {j.get('price_grounding', 'n/a')}/2 | {why} |")
    lines.append("")

    failed = [r for r in results if not r.get("passed")]
    if failed:
        lines += ["## Failure details", ""]
        for r in failed:
            lines += [f"### {r['id']}", ""]
            if "error" in r:
                lines += [f"Error: `{r['error']}`", ""]
                continue
            j = r["judge"]
            lines += [f"- Summary: {j['summary']}", f"- Task: {j['task_completed_reason']}",
                      f"- Follow-up: {j['followup_reason']}", f"- Relevance: {j['relevance_reason']}"]
            missed = [p for p in j["preferences"] if p["score"] < 2]
            if missed:
                lines.append("- Preferences below 2: " + "; ".join(
                    f"{'[MUST] ' if p.get('must') else ''}{p['preference']} = {p['score']} ({p['evidence']})" for p in missed))
            unlabeled = [a["assumption"] for a in j.get("assumptions", []) if a.get("material", True) and not a["labeled"]]
            if unlabeled:
                lines.append("- Unlabeled material assumptions: " + "; ".join(unlabeled))
            lines += [f"- Price grounding {j.get('price_grounding')}/2: {j.get('price_grounding_reason', '')}",
                      f"- Numbers consistent: {j.get('numbers_consistent')} ({j.get('numbers_reason', '')})",
                      f"- Off-target content: {j.get('off_target_content')} ({j.get('off_target_reason', '')})"]
            lines.append("")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", help="python:<path>:<factory> or http(s) URL (not needed with --regrade)")
    ap.add_argument("--cases", nargs="+", default=[str(HERE / "cases.jsonl")], help="one or more .jsonl case files")
    ap.add_argument("--ids", nargs="*", help="only run these case ids")
    ap.add_argument("--tags", nargs="*", help="only run cases with any of these tags")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--no-judge", action="store_true", help="code checks only; no pass/fail verdict")
    ap.add_argument("--baseline", help="summary.json from a previous run, for comparison")
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--regrade", help="results.jsonl from a previous run: re-judge its saved transcripts with the "
                                      "current rubric instead of running the agent again (isolates rubric changes)")
    args = ap.parse_args()

    cases = load_cases([Path(p) for p in args.cases], args.ids, args.tags, args.limit)
    judge = None
    if not args.no_judge:
        from judge import Judge
        judge = Judge()

    if args.regrade:
        if not judge:
            sys.exit("--regrade needs the judge; drop --no-judge")
        saved = {r["id"]: r for r in map(json.loads, Path(args.regrade).read_text(encoding="utf-8").splitlines())
                 if "turns" in r}
        cases = [c for c in cases if c["id"] in saved]
        target_name = f"regrade of {args.regrade}"
        print(f"Re-grading {len(cases)} saved transcript(s) with rubric v{CRITERIA.get('version', 1)} ...")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(lambda c: regrade_case(c, saved[c["id"]], judge), cases))
    else:
        target = load_target(args.target)
        target_name = target.name
        print(f"Running {len(cases)} case(s) against {target.name} ...")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(lambda c: run_case(c, target, judge), cases))
    for r in results:
        status = "ERROR" if "error" in r else ("PASS" if r.get("passed") else ("FAIL" if judge else "done"))
        print(f"  {status:5} {r['id']} ({r['seconds']}s) {', '.join(r.get('fail_reasons', []))}")

    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = summarize(results, target_name, judge.model if judge else None)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8")) if args.baseline else None
    (out_dir / "report.md").write_text(render_report(summary, results, baseline), encoding="utf-8")

    if summary["pass_rate"] is not None:
        print(f"\nPass rate: {summary['pass_rate']:.0%}  |  mean coverage: {summary['mean_coverage']:.0%}")
    print(f"Report: {out_dir / 'report.md'}")


if __name__ == "__main__":
    main()
