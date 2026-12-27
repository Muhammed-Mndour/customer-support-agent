"""Runs the agent on a stored conversation. Used when a customer writes, and when a
supervisor decides and the customer has to be told."""

import agent  # importing it also loads .env (model, base URL, key)
from providers import MODEL_ERRORS, make_client

# One connection to the model for the whole app, like the repositories.
model_client = make_client()  # Claude, Ollama or Gemini, from .env


def run_agent(messages, customer_id, request_approval=None):
    """Run the agent on a conversation. On failure, undo what this turn added, so the
    conversation stays valid. Returns (status, reply).

    customer_id is the conversation's owner: every tool call is forced to use it, so
    the model can't be talked into another customer's orders."""
    turn_start = len(messages) - 1  # the last message is the one that started this turn
    try:
        reply = agent.run_agent_turn(
            model_client,
            messages,
            on_event=lambda kind, data: None,  # nobody watches the steps live
            request_approval=request_approval,
            customer_id=customer_id,
        )
        return "done", reply
    except agent.TurnFailed as exc:
        # The agent couldn't finish (step limit, refusal, cut-off reply): pass on its
        # message for the customer.
        del messages[turn_start:]
        return "failed", str(exc)
    except MODEL_ERRORS:
        del messages[turn_start:]
        return "unavailable", None
