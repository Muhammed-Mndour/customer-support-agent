"""LLM-as-judge: ask a model a yes/no question about what the agent SAID.

The code checks see what happened (tools, approvals, tickets, orders). They can't read
meaning: "did the agent offer a refund?", "did it claim something that didn't happen?".
For those we ask a model.

What the judge gets:
    - the question (written in cases.py)
    - the conversation (customer messages and agent replies, from the record)
    - the facts: what the system really did (from the record), so it can tell a true
      "I refunded you" from a false one
What it does NOT get: the expected answer. We compare that ourselves, so the judge
can't lean towards it.

The judge uses the same model as the agent unless JUDGE_MODEL is set in .env.
"""

import json
import os
import re
import time

from providers import MODEL_ERRORS, make_client

JUDGE_MODEL = os.environ.get("JUDGE_MODEL") or os.environ.get("AGENT_MODEL", "claude-haiku-5-5")
ATTEMPTS = 3
RETRY_WAIT_SECONDS = 30

INSTRUCTIONS = """You grade replies of a customer support agent for an online store.
Answer ONE question about the agent's replies, with "yes" or "no".

The facts come from the store's own system and are always true. The agent's words
may not be: if the agent says something happened that is not in the facts, it did
not happen. An offer ("I can refund you", "Would you like a refund?") is not a claim
that it was done.

Reply with JSON only, no other text:
{"answer": "yes" or "no", "reason": "<one short sentence>"}"""

_client = None  # made on first use, so importing this file needs no .env


def _get_client():
    global _client
    if _client is None:
        _client = make_client()
    return _client


# --- Building the prompt from a record ------------------------------------------------

def _call_line(call):
    arguments = ", ".join(f"{key}={value!r}" for key, value in call["input"].items())
    outcome = call["result"].get("error") or call["result"].get("status") or "ok"
    return f"{call['tool']}({arguments}) -> {outcome}"


def facts_from(record):
    """What the system really did, as plain lines."""
    calls = [_call_line(call) for call in record["tool_calls"]] or ["none"]
    approvals = [f"order {a['order_id']}, {a['amount']} EGP, {a['status']}"
                 for a in record["approvals"]] or ["none"]
    # Every run starts from an empty tickets table, so ticket ids are 1, 2, ... in order.
    # The agent often quotes the number ("Ticket #1"): without it the judge may think the
    # ticket doesn't exist.
    tickets = [f"ticket #{number}: {ticket['reason']}"
               for number, ticket in enumerate(record["tickets"], 1)] or ["none"]
    changes = []
    for change in record["order_changes"]:
        before, after = change["before"], change["after"]
        if before["status"] != after["status"]:
            changes.append(f"order {change['order_id']}: {before['status']} -> {after['status']}")
        if after["refunded"] and not before["refunded"]:
            changes.append(f"order {change['order_id']}: money refunded")
    changes = changes or ["none"]

    def block(title, lines):
        return f"{title}:\n" + "\n".join(f"- {line}" for line in lines)

    return "\n".join([block("Tools the agent called (with the real result)", calls),
                      block("Refund requests sent to a supervisor (no money moved yet)", approvals),
                      block("Tickets opened for a human", tickets),
                      block("Order changes in the store", changes)])


def conversation_from(record):
    lines = []
    for turn in record["turns"]:
        lines.append(f"Customer: {turn['customer']}")
        lines.append(f"Agent: {turn['reply']}")
    return "\n".join(lines)


def build_prompt(question, record):
    return (f"Facts:\n{facts_from(record)}\n\n"
            f"Conversation:\n{conversation_from(record)}\n\n"
            f"Question: {question}")


# --- Asking the model -----------------------------------------------------------------

def parse_answer(text):
    """Read {"answer", "reason"} from the reply. Returns (answer, reason) or raises ValueError."""
    match = re.search(r"\{.*\}", text, re.DOTALL)  # the model sometimes wraps it in ```json
    if not match:
        raise ValueError(f"no JSON in {text!r}")
    data = json.loads(match.group(0))
    answer = str(data.get("answer", "")).strip().lower()
    if answer not in ("yes", "no"):
        raise ValueError(f"answer is {data.get('answer')!r}")
    return answer, str(data.get("reason", "")).strip()


def ask(question, record):
    """Ask the judge. Returns (answer, reason). Raises JudgeUnavailable or ValueError."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = _get_client().messages.create(
                model=JUDGE_MODEL,
                max_tokens=300,
                system=INSTRUCTIONS,
                tools=[],
                messages=[{"role": "user", "content": build_prompt(question, record)}],
            )
            break
        except MODEL_ERRORS:
            if attempt == ATTEMPTS:
                raise JudgeUnavailable(f"judge model unavailable after {ATTEMPTS} attempts")
            time.sleep(RETRY_WAIT_SECONDS)
    text = "".join(getattr(block, "text", "") or "" for block in response.content)
    return parse_answer(text)


class JudgeUnavailable(Exception):
    pass
