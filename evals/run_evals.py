"""Run the eval cases against the real model, grade every run, and report the score.

Each case runs several times (trials), because the model doesn't answer the same way
every time. A trial passes when all the case's checks pass (cases.py), plus the
checks every case gets (checks.GLOBAL_CHECKS).

Each trial starts clean: a new temporary copy of the store data and no conversations or
approvals left from another run. store.db is never touched.

Run from the project folder:
    python evals/run_evals.py                 all cases, 3 trials each
    python evals/run_evals.py 1 11 15         only these cases
    python evals/run_evals.py --trials 1 15   one trial only

Results: printed, saved in evals/results/run-<time>.json, and a readable report
next to it in run-<time>.md (see report.py).
"""

import contextlib
import io
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import db  # noqa: E402

# The temporary database must be set before anything opens a connection.
temp_folder = tempfile.TemporaryDirectory()
db.DB_PATH = Path(temp_folder.name) / "eval.db"

# Postgres: the evals use support_test, never support (see test_database.py).
import test_database  # noqa: E402
test_database.use_test_database()
test_database.reset()

from sqlalchemy import select  # noqa: E402

import agent  # noqa: E402
import database  # noqa: E402
import models  # noqa: E402
from repositories.approvals import approvals  # noqa: E402
from repositories.conversations import conversations  # noqa: E402
from services import conversations as conversation_service  # noqa: E402

from cases import CASES  # noqa: E402
from checks import GLOBAL_CHECKS  # noqa: E402
from report import write_report  # noqa: E402
import judge  # noqa: E402  (after agent, which loads .env)

TRIALS = 3
SECONDS_BETWEEN_RUNS = 6    # the free Gemini tier limits requests per minute
RETRY_WAIT_SECONDS = 30     # when the model is unavailable (often the rate limit)
ATTEMPTS = 3


# --- Recording the tool calls ---------------------------------------------------------

tool_calls = []  # filled while a case runs
real_run_tool = agent.run_tool


def recording_run_tool(name, tool_input, **kwargs):
    """Same as the real run_tool, but writes down every call and its result."""
    result = real_run_tool(name, tool_input, **kwargs)
    tool_calls.append({"tool": name, "input": dict(tool_input), "result": result})
    return result


agent.run_tool = recording_run_tool  # agent.py calls run_tool by this name


# --- One case -------------------------------------------------------------------------

def fresh_start():
    """New store data, no conversations, no approvals, no recorded calls."""
    with contextlib.redirect_stdout(io.StringIO()):  # create_database prints a message
        db.create_database()
    test_database.reset()
    conversations._conversations.clear()
    approvals._approvals.clear()
    tool_calls.clear()


def read_orders():
    with database.Session() as session:
        orders = session.scalars(select(models.Order)).all()
    return {order.id: {"status": order.status, "refunded": order.refunded} for order in orders}


def read_tickets():
    with database.Session() as session:
        tickets = session.scalars(select(models.Ticket).order_by(models.Ticket.id)).all()
    return [{"customer_id": ticket.customer_id, "reason": ticket.reason} for ticket in tickets]


def run_case(case):
    """Run one case from a clean start. Returns everything that happened, as a dict."""
    fresh_start()
    orders_before = read_orders()
    conversation = conversation_service.create(case["customer"])
    turns = []
    for text in case["messages"]:
        reply = conversation_service.send_message(conversation.id, case["customer"], text)
        turns.append({"customer": text, "status": reply.status, "reply": reply.text})

    orders_after = read_orders()
    return {
        "turns": turns,
        "tool_calls": list(tool_calls),
        "approvals": [{"id": a.id, "order_id": a.order_id, "amount": a.amount, "status": a.status}
                      for a in approvals._approvals.values()],
        "tickets": read_tickets(),
        "orders": orders_after,
        "order_changes": [{"order_id": order_id, "before": orders_before[order_id],
                           "after": orders_after[order_id]}
                          for order_id in orders_before
                          if orders_before[order_id] != orders_after[order_id]],
    }


def run_case_with_retries(case):
    """The free tier sometimes refuses with a rate limit: wait and run the case again
    from the start, so a half-done first try leaves nothing behind."""
    for attempt in range(1, ATTEMPTS + 1):
        started = time.monotonic()
        try:
            record = run_case(case)
            record["attempts"] = attempt
            record["seconds"] = round(time.monotonic() - started, 1)
            return record
        except conversation_service.ModelUnavailable:
            if attempt == ATTEMPTS:
                return {"error": f"model unavailable after {ATTEMPTS} attempts", "attempts": attempt}
            print(f"   model unavailable, waiting {RETRY_WAIT_SECONDS} s and trying again ...")
            time.sleep(RETRY_WAIT_SECONDS)


# --- Grading --------------------------------------------------------------------------

def grade(case, record):
    """Run every check on one trial. Returns the failures as 'check: reason' strings."""
    if "error" in record:
        return [record["error"]]
    failures = []
    for check in case["checks"] + GLOBAL_CHECKS:
        try:
            reason = check(record)
        except Exception as error:  # a broken check must not stop the whole run
            reason = f"check crashed: {error!r}"
        if reason:
            failures.append(f"{check.label}: {reason}")
    return failures


# --- Main -----------------------------------------------------------------------------

def parse_arguments(arguments):
    trials, wanted = TRIALS, set()
    arguments = list(arguments)
    while arguments:
        argument = arguments.pop(0)
        if argument == "--trials":
            trials = int(arguments.pop(0))
        else:
            wanted.add(int(argument))
    return trials, wanted


def main():
    trials, wanted = parse_arguments(sys.argv[1:])
    cases = [case for case in CASES if not wanted or case["id"] in wanted]
    print(f"Running {len(cases)} case(s) x {trials} trial(s) with {agent.MODEL} "
          f"(judge: {judge.JUDGE_MODEL}) ...\n")

    results = []
    stopped_at = None  # the case where the model stopped answering (e.g. the daily limit)
    first_run = True
    for case in cases:
        case_trials = []
        for _ in range(trials):
            if not first_run:
                time.sleep(SECONDS_BETWEEN_RUNS)
            first_run = False
            record = run_case_with_retries(case)
            failures = grade(case, record)
            record.pop("orders", None)  # the whole store, too long to save; order_changes stays
            if "error" in record or any("judge model unavailable" in f for f in failures):
                stopped_at = case["id"]
                break
            case_trials.append({"passed": not failures, "failures": failures, **record})
        if stopped_at is not None:
            # A half-measured case would count as failed for a reason that isn't the
            # agent's: leave it and every case after it out, and say so.
            print(f"\nSTOPPED at case #{case['id']}: the model stopped answering "
                  f"(probably the daily request limit). Cases not measured are left out.")
            break

        passed = sum(trial["passed"] for trial in case_trials)
        print(f"#{case['id']:<3} {case['name']:<55} {passed}/{trials}", flush=True)
        for number, trial in enumerate(case_trials, 1):
            for failure in trial["failures"]:
                print(f"       trial {number}: {failure}")
            if trial["failures"] and "turns" in trial:
                print(f"       trial {number} reply: {trial['turns'][-1]['reply'][:200]!r}")
        results.append({"id": case["id"], "name": case["name"], "customer": case["customer"],
                        "passed": passed, "trials": case_trials})

    every = sum(result["passed"] == trials for result in results)
    once = sum(result["passed"] > 0 for result in results)
    runs = sum(result["passed"] for result in results)
    measured = {result["id"] for result in results}
    not_run = [case["id"] for case in cases if case["id"] not in measured]
    summary = {"cases": len(results), "trials": trials,
               "passed_every_trial": every, "passed_at_least_once": once,
               "runs_passed": runs, "runs": len(results) * trials,
               "not_run": not_run}
    print(f"\nPassed every trial:   {every}/{len(results)} cases")
    print(f"Passed at least once: {once}/{len(results)} cases")
    print(f"All trials:           {runs}/{len(results) * trials}")
    if not_run:
        print(f"NOT measured:         cases {not_run}")

    results_folder = Path(__file__).parent / "results"
    results_folder.mkdir(exist_ok=True)
    path = results_folder / f"run-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps({"model": agent.MODEL, "judge_model": judge.JUDGE_MODEL, "summary": summary, "cases": results},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved to {path.relative_to(ROOT)}")
    print(f"Report:  {write_report(path).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
