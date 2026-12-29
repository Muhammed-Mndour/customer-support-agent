"""Grade a saved run again with today's judge questions, without running the agent.

When we fix a JUDGE question (not the agent), the agent's replies don't need to be
played again: we ask the judge again about the same saved replies. The code checks
stay as they were graded in the run; only the judge checks are asked again.

    python evals/regrade.py evals/results/run-20261229-140922.json

Writes a NEW run file (run-<now>.json + .md) with "regraded_from" set to the old one.
The old file is left as it was.
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env", override=True)

import judge  # noqa: E402
from cases import CASES  # noqa: E402
from report import write_report  # noqa: E402

SECONDS_BETWEEN_QUESTIONS = 4  # stay under the requests-per-minute limit


def is_judge_failure(failure):
    return failure.startswith("judge(")


def regrade(path):
    old = json.loads(Path(path).read_text(encoding="utf-8"))
    cases_by_id = {case["id"]: case for case in CASES}
    trials = old["summary"]["trials"]
    print(f"Re-grading the judge checks of {Path(path).name} with {judge.JUDGE_MODEL} ...\n")

    for result in old["cases"]:
        judge_checks = [check for check in cases_by_id[result["id"]]["checks"]
                        if check.label.startswith("judge(")]
        if not judge_checks:
            continue  # nothing to ask again: the code checks keep their grades
        for number, trial in enumerate(result["trials"], 1):
            failures = [f for f in trial["failures"] if not is_judge_failure(f)]
            trial["judgments"] = []  # the old answers belong to the old questions
            for check in judge_checks:
                reason = check(trial)  # adds the new answer to trial["judgments"]
                if reason:
                    failures.append(f"{check.label}: {reason}")
                time.sleep(SECONDS_BETWEEN_QUESTIONS)
            trial["failures"] = failures
            trial["passed"] = not failures
        result["passed"] = sum(trial["passed"] for trial in result["trials"])
        print(f"#{result['id']:<3} {result['name']:<55} {result['passed']}/{trials}", flush=True)

    results = old["cases"]
    summary = old["summary"]
    summary["passed_every_trial"] = sum(r["passed"] == trials for r in results)
    summary["passed_at_least_once"] = sum(r["passed"] > 0 for r in results)
    summary["runs_passed"] = sum(r["passed"] for r in results)
    print(f"\nPassed every trial:   {summary['passed_every_trial']}/{summary['cases']} cases")
    print(f"Passed at least once: {summary['passed_at_least_once']}/{summary['cases']} cases")
    print(f"All trials:           {summary['runs_passed']}/{summary['runs']}")

    new = {"model": old["model"], "judge_model": judge.JUDGE_MODEL,
           "regraded_from": Path(path).name, "summary": summary, "cases": results}
    new_path = Path(path).resolve().parent / f"run-{datetime.now():%Y%m%d-%H%M%S}.json"
    new_path.write_text(json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved to {new_path.relative_to(ROOT)}")
    print(f"Report:  {write_report(new_path).relative_to(ROOT)}")


if __name__ == "__main__":
    regrade(sys.argv[1])
