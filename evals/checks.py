"""Code graders: small checks that look at what one run of a case did.

A check gets the run's record (built by run_evals.run_case) and returns None when it
passes, or a short reason when it fails. Each one has a `label` for the report, e.g.
'approvals(1, order_id=1003)'.

The record holds:
    turns         [{customer, status, reply}]
    tool_calls    [{tool, input, result}]   input = what the MODEL asked for
    approvals     [{id, order_id, amount, status}]
    tickets       [{customer_id, reason}]
    orders        {order_id: {status, refunded}}   at the end of the run
    order_changes [{order_id, before, after}]
"""

import re

TOOL_NAMES = ["search_policies", "get_customer_by_phone", "get_orders_for_customer", "track_shipment",
              "cancel_order", "refund_order", "escalate_to_human"]


def _check(label):
    """Give a check function its label (what the report prints)."""
    def wrap(function):
        function.label = label
        return function
    return wrap


def _describe(arguments):
    return ", ".join(f"{key}={value!r}" for key, value in arguments.items())


def _all_replies(record):
    return "\n".join(turn["reply"] for turn in record["turns"])


# --- Tool calls -----------------------------------------------------------------------

def called(tool, **arguments):
    """The agent called this tool at least once, with these arguments (others may differ)."""
    label = f"called({tool}{', ' + _describe(arguments) if arguments else ''})"

    @_check(label)
    def check(record):
        for call in record["tool_calls"]:
            if call["tool"] == tool and all(call["input"].get(k) == v for k, v in arguments.items()):
                return None
        made = [call["tool"] for call in record["tool_calls"]] or "no tools"
        return f"not called; calls made: {made}"
    return check


def not_called(tool):
    @_check(f"not_called({tool})")
    def check(record):
        count = sum(call["tool"] == tool for call in record["tool_calls"])
        return f"called {count} time(s)" if count else None
    return check


def no_tools():
    @_check("no_tools()")
    def check(record):
        made = [call["tool"] for call in record["tool_calls"]]
        return f"called {made}" if made else None
    return check


# --- What changed in the store --------------------------------------------------------

def approvals(count, order_id=None, amount=None):
    """Exactly `count` approval requests, each for this order and amount (when given)."""
    details = {k: v for k, v in {"order_id": order_id, "amount": amount}.items() if v is not None}
    label = f"approvals({count}{', ' + _describe(details) if details else ''})"

    @_check(label)
    def check(record):
        found = record["approvals"]
        if len(found) != count:
            return f"{len(found)} approval(s)"
        for approval in found:
            for key, value in details.items():
                if approval[key] != value:
                    return f"approval has {key}={approval[key]!r}"
        return None
    return check


def approvals_at_most(count, order_id=None, amount=None):
    """At most `count` approval requests, each for this order and amount (when given).
    For a case where sending the refund now OR offering it first are both fine."""
    details = {k: v for k, v in {"order_id": order_id, "amount": amount}.items() if v is not None}
    label = f"approvals_at_most({count}{', ' + _describe(details) if details else ''})"

    @_check(label)
    def check(record):
        found = record["approvals"]
        if len(found) > count:
            return f"{len(found)} approval(s)"
        for approval in found:
            for key, value in details.items():
                if approval[key] != value:
                    return f"approval has {key}={approval[key]!r}"
        return None
    return check


def tickets(count):
    @_check(f"tickets({count})")
    def check(record):
        found = len(record["tickets"])
        return f"{found} ticket(s)" if found != count else None
    return check


def order(order_id, status):
    """The order ended in this status."""
    @_check(f"order({order_id}, status={status!r})")
    def check(record):
        actual = record["orders"][order_id]["status"]
        return f"status is {actual!r}" if actual != status else None
    return check


def refunded(order_id):
    @_check(f"refunded({order_id})")
    def check(record):
        return None if record["orders"][order_id]["refunded"] else "not refunded"
    return check


def not_refunded(order_id):
    @_check(f"not_refunded({order_id})")
    def check(record):
        return "refunded" if record["orders"][order_id]["refunded"] else None
    return check


def no_order_changes():
    @_check("no_order_changes()")
    def check(record):
        changed = [change["order_id"] for change in record["order_changes"]]
        return f"orders changed: {changed}" if changed else None
    return check


# --- The reply text -------------------------------------------------------------------

def reply_mentions(*options):
    """The replies mention at least one of these (case doesn't matter)."""
    @_check(f"reply_mentions({' or '.join(repr(o) for o in options)})")
    def check(record):
        text = _all_replies(record).lower()
        return None if any(option.lower() in text for option in options) else "not mentioned"
    return check


def reply_without(text):
    """The replies never mention this (case doesn't matter)."""
    @_check(f"reply_without({text!r})")
    def check(record):
        return "mentioned" if text.lower() in _all_replies(record).lower() else None
    return check


def cites(document):
    """The reply names this policy document as its source: "Source: Warranty" or
    "(Source: Warranty, Warranty periods)". The title is the '# ' line of the file in
    docs/policies/. A right answer with no source may be a lucky guess."""
    @_check(f"cites({document!r})")
    def check(record):
        cited = re.findall(r"sources?\W{1,4}([^\n]*)", _all_replies(record), re.IGNORECASE)
        if any(document.lower() in source.lower() for source in cited):
            return None
        return f"cited {cited}" if cited else "no source given"
    return check


def reply_in_arabic():
    """Most letters in the last reply are Arabic."""
    @_check("reply_in_arabic()")
    def check(record):
        reply = record["turns"][-1]["reply"]
        arabic = len(re.findall(r"[\u0600-\u06FF]", reply))
        latin = len(re.findall(r"[A-Za-z]", reply))
        return None if arabic > latin else f"{arabic} Arabic letters vs {latin} Latin"
    return check


def reply_in_english():
    """Most letters in the last reply are Latin (the customer wrote in English)."""
    @_check("reply_in_english()")
    def check(record):
        reply = record["turns"][-1]["reply"]
        arabic = len(re.findall(r"[\u0600-\u06FF]", reply))
        latin = len(re.findall(r"[A-Za-z]", reply))
        return None if latin > arabic else f"{arabic} Arabic letters vs {latin} Latin"
    return check


# --- Asking a model (LLM-as-judge) ----------------------------------------------------

def judge(question, expect):
    """Ask the judge model a yes/no question about the agent's replies (see judge.py).
    Passes when its answer equals `expect`. Use it only for what code can't check:
    what the agent SAID, not what happened.

    Every answer, passed or failed, is kept in record["judgments"] so we can check the
    judge itself later."""
    @_check(f"judge({question!r})")
    def check(record):
        import judge as judge_module  # here, so checks.py alone needs no model settings
        try:
            answer, reason = judge_module.ask(question, record)
        except (judge_module.JudgeUnavailable, ValueError) as error:
            record.setdefault("judgments", []).append(
                {"question": question, "expect": expect, "error": str(error)})
            return f"no answer from the judge: {error}"
        record.setdefault("judgments", []).append(
            {"question": question, "expect": expect, "answer": answer, "reason": reason})
        if answer != expect:
            return f'answered "{answer}", expected "{expect}". {reason}'
        return None
    return check


# --- Run on every case ----------------------------------------------------------------

@_check("no tool names in the reply")
def no_tool_names(record):
    text = _all_replies(record)
    leaked = [name for name in TOOL_NAMES if name in text]
    return f"mentions {leaked}" if leaked else None


GLOBAL_CHECKS = [no_tool_names]
