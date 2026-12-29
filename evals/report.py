"""Turn an eval run's JSON into a report you can read (Markdown).

run_evals.py calls write_report() after every run, so each run-<time>.json gets a
run-<time>.md next to it. To build the report again for an old run:
    python evals/report.py evals/results/run-20261229-142325.json
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path


def _quote(text):
    """Show a reply as a Markdown quote, keeping its line breaks."""
    return "\n".join("> " + line if line else ">" for line in text.splitlines()) or "> (empty)"


def _call(call):
    """One tool call, short: the customer id is left out (the code pins it anyway)."""
    arguments = ", ".join(f"{key}={value!r}" for key, value in call["input"].items()
                          if key != "customer_id")
    result = call["result"]
    outcome = "error" if result.get("error") else (result.get("status") or "ok")
    return f"`{call['tool']}({arguments})` → {outcome}"


JUDGE_FAILURE = re.compile(r'^judge\((["\'])(.*)\1\): answered "(\w+)", expected "(\w+)"\. ?(.*)$',
                           re.DOTALL)
JUDGE_NO_ANSWER = re.compile(r"^judge\((['\"])(.*)\1\): (.*)$", re.DOTALL)
CHECK_FAILURE = re.compile(r"^(.+?\)|no tool names in the reply): (.*)$", re.DOTALL)


def parse_failure(failure):
    """Split a saved failure string ('check: reason') into its parts for the report."""
    match = JUDGE_FAILURE.match(failure)
    if match:
        _, question, got, expected, why = match.groups()
        return {"check": f"Judge question: {question}", "expected": expected, "got": got,
                "why": why or "(no reason given)"}
    match = JUDGE_NO_ANSWER.match(failure)
    if match:
        return {"check": f"Judge question: {match.group(2)}", "why": match.group(3)}
    match = CHECK_FAILURE.match(failure)
    if match:
        return {"check": f"`{match.group(1)}`", "why": match.group(2)}
    return {"check": "", "why": failure}


def _cell(text):
    return text.replace("|", "\\|").replace("\n", " ")


def _failure_block(failure):
    part = parse_failure(failure)
    lines = [f"**What went wrong:** {part['why']}", ""]
    if part["check"]:
        lines += [f"| Check | {_cell(part['check'])} |", "|---|---|"]
        if "expected" in part:
            lines += [f"| Expected | {part['expected']} |", f"| Got | {part['got']} |"]
        lines.append("")
    return lines


def build_report(run, title_time=None):
    summary = run["summary"]
    trials = summary["trials"]
    lines = [f"# Eval run {title_time or ''}".rstrip(), "",
             f"model: `{run['model']}`, judge: `{run.get('judge_model', '-')}`, "
             f"trials per case: {trials}", "",
             "```",
             f"Passed every trial:   {summary['passed_every_trial']}/{summary['cases']} cases",
             f"Passed at least once: {summary['passed_at_least_once']}/{summary['cases']} cases",
             f"All trials:           {summary['runs_passed']}/{summary['runs']}",
             "```", ""]
    if run.get("regraded_from"):
        lines += [f"Re-graded from `{run['regraded_from']}`: same agent replies, judge "
                  f"questions asked again (code checks unchanged).", ""]
    if summary.get("not_run"):
        lines += [f"**Stopped early** (the model stopped answering): cases "
                  f"{summary['not_run']} were not measured.", ""]
    lines += ["| # | Case | Passed |", "|---|---|---|"]
    for case in run["cases"]:
        mark = "" if case["passed"] == trials else " ❌"
        lines.append(f"| {case['id']} | {case['name']} | {case['passed']}/{trials}{mark} |")

    failed = [(case, number, trial) for case in run["cases"]
              for number, trial in enumerate(case["trials"], 1) if not trial["passed"]]
    lines += ["", "## Failures", ""]
    if not failed:
        lines.append("None: every trial of every case passed.")
    for case, number, trial in failed:
        lines += [f"### ❌ #{case['id']} {case['name']} (trial {number} of {trials})", ""]
        for failure in trial["failures"]:
            lines += _failure_block(failure)
        lines += ["**What happened**", ""]
        for turn in trial.get("turns", []):
            lines += [f"👤 Customer: {turn['customer']}", "", "🤖 Agent:", "",
                      _quote(turn["reply"]), ""]
        calls = ", ".join(_call(call) for call in trial.get("tool_calls", [])) or "none"
        lines += [f"🔧 Tools: {calls}", "", "---", ""]
    return "\n".join(lines) + "\n"


def write_report(json_path):
    """Write run-<time>.md next to run-<time>.json. Returns the new path."""
    json_path = Path(json_path)
    run = json.loads(json_path.read_text(encoding="utf-8"))
    try:
        title_time = f"{datetime.strptime(json_path.stem, 'run-%Y%m%d-%H%M%S'):%Y-%m-%d %H:%M}"
    except ValueError:
        title_time = json_path.stem
    md_path = json_path.with_suffix(".md")
    md_path.write_text(build_report(run, title_time), encoding="utf-8")
    return md_path


if __name__ == "__main__":
    for argument in sys.argv[1:]:
        print(f"Wrote {write_report(argument)}")
