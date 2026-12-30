"""Talking to the agent: open a conversation, send a message, read the history."""

import re
from dataclasses import dataclass
from typing import Literal

from repositories.approvals import Approval, approvals
from repositories.conversations import ConversationChanged, conversations
from services.agent_runner import run_agent


class ConversationNotFound(Exception):
    """No such conversation, or it isn't this user's. The caller isn't told which, so
    the reply doesn't confirm that someone else's conversation exists."""


class ModelUnavailable(Exception):
    """The model itself couldn't be reached: our dependency is down, not the request."""


# Raised by send_message too: another message to the same conversation was answered
# at the same time, so this turn wasn't saved. Re-exported for the router.
ConversationChanged = ConversationChanged


@dataclass
class AgentReply:
    status: Literal["done", "failed", "pending_approval"]
    text: str
    approval: Approval | None = None  # only when status is "pending_approval"


def create(customer_id):
    return conversations.create(customer_id)


def send_message(conversation_id, customer_id, text):
    """Run the agent on a customer's message and return its AgentReply.

    Raises ConversationNotFound or ModelUnavailable.
    """
    conversation = conversations.get(conversation_id)
    if conversation is None or conversation.customer_id != customer_id:
        raise ConversationNotFound()

    # Big refunds are recorded as approval requests instead of waiting for a person.
    created = []  # made in this turn: deleted if the turn fails
    sent = []     # every request this turn answered with, new or already waiting

    def request_approval(details):
        # Asking again for an order that is already waiting returns the same request,
        # so the supervisor sees each order once (idempotent, like PUT). Once it is
        # decided, a new request can be made.
        approval = approvals.find_pending(details["order_id"])
        if approval is None:
            approval = approvals.create(conversation.id, conversation.customer_id,
                                        details["order_id"], details["amount_egp"])
            created.append(approval)
        sent.append(approval)
        return approval.id

    # The agent loop adds its tool calls and answer to this same list; save() below
    # writes the new ones to the messages table.
    # Tell the model who is writing, so it doesn't have to ask for a phone number.
    # The id is the conversation's owner, which came from the login token.
    conversation.messages.append({"role": "user",
                                  "content": CUSTOMER_TAG.format(conversation.customer_id) + text})
    result, reply = run_agent(conversation.messages, conversation.customer_id, request_approval)

    if result != "done":
        # The turn was undone, so the requests it made go too. One that was already
        # waiting from an earlier turn stays.
        for approval in created:
            approvals.delete(approval.id)
    # Write this turn's messages (none if it was undone). If another request wrote to
    # the conversation meanwhile, this turn is dropped like a failed one.
    try:
        conversations.save(conversation)
    except ConversationChanged:
        for approval in created:
            approvals.delete(approval.id)
        raise
    if result == "unavailable":
        raise ModelUnavailable()
    if result == "failed":
        return AgentReply("failed", reply)
    if sent:
        return AgentReply("pending_approval", reply, sent[-1])
    return AgentReply("done", reply)


def history(conversation_id, user, limit):
    """Return the latest messages as {"role", "text"}, or raise ConversationNotFound.

    The owner may read it, and so may the supervisor (to see what the customer said
    before deciding a refund)."""
    conversation = conversations.get(conversation_id)
    may_read = conversation is not None and (
        user.role == "supervisor" or conversation.customer_id == user.customer_id
    )
    if not may_read:
        raise ConversationNotFound()
    return visible_messages(conversation.messages)[-limit:]


# --- Internal messages and what the customer saw ---------------------------------------

CUSTOMER_TAG = "[customer_id: {}]\n"                       # added to each customer message
CUSTOMER_TAG_PATTERN = re.compile(r"^\[customer_id: \d+\]\n")   # and removed for the history


def _field(block, name):
    """Blocks from the model are SDK objects; blocks the agent built itself are dicts."""
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)


def visible_messages(messages):
    """Turn the agent's message list into what the customer and the agent said to each
    other: drop tool calls, tool results, thinking, supervisor notes and the customer_id tag."""
    visible = []
    for message in messages:
        content = message["content"]
        if message["role"] == "user":
            # A customer message is a string; tool results are lists. Supervisor notes are
            # strings too, but the system wrote them, so the customer never saw them.
            if isinstance(content, str) and not content.startswith("[supervisor decision"):
                visible.append({"role": "customer", "text": CUSTOMER_TAG_PATTERN.sub("", content)})
            continue
        if any(_field(block, "type") == "tool_use" for block in content):
            continue  # the agent asking for a tool, not talking to the customer
        text = "\n".join(_field(block, "text") for block in content
                         if _field(block, "type") == "text")
        if text:
            visible.append({"role": "agent", "text": text})
    return visible
