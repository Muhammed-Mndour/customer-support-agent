"""A supervisor's decision on a big refund: carry it out, then tell the customer."""

from dataclasses import dataclass

import tools
from repositories.approvals import Approval, approvals
from repositories.conversations import ConversationChanged, conversations
from services.agent_runner import run_agent

DECISION_NOTE = "[supervisor decision on {}: {}]"  # written by the system, not the customer


class ApprovalNotFound(Exception):
    """No such request in this conversation."""


class AlreadyDecided(Exception):
    """The request was approved or rejected before. args[0] says which."""


@dataclass
class Decision:
    """The result, for the supervisor who made the decision."""
    approval: Approval
    refunded: bool
    outcome: str  # written by the code, so it is the same every time
    customer_message: str | None  # the agent's message to the customer; None if it failed


def list_by_status(status, limit):
    """The oldest `limit` approvals with this status, and how many there are in all.

    For the supervisor: it covers every customer's conversations.
    """
    return approvals.list_by_status(status, limit)


def decide(conversation_id, approval_id, decision):
    """Carry out "approve" or "reject", tell the customer, and return a Decision.

    The caller must already know this is a supervisor. It can be any customer's
    conversation, so there is no ownership check.
    Raises ApprovalNotFound or AlreadyDecided.
    """
    conversation = conversations.get(conversation_id)
    approval = approvals.get(approval_id)
    if conversation is None or approval is None or approval.conversation_id != conversation_id:
        raise ApprovalNotFound()
    if approval.status != "pending":
        raise AlreadyDecided(approval.status)

    # Record the decision before anything else, so a second request is refused even if
    # the agent fails below. One UPDATE ... WHERE status = 'pending': if two supervisors
    # click at the same moment, only one of them gets the row.
    new_status = "approved" if decision == "approve" else "rejected"
    if not approvals.decide(approval.id, new_status):
        raise AlreadyDecided(approvals.get(approval.id).status)
    approval.status = new_status

    refunded = False
    if decision == "approve":
        # The rules are checked again now: ownership, order state, not refunded twice.
        # The return window counts from the day the customer asked, not from today.
        result = tools.refund_order(approval.customer_id, approval.order_id,
                                    approve_refund=lambda details: True,
                                    requested_on=approval.created_at.astimezone().date())
        refunded = bool(result.get("refunded"))
        if refunded:
            outcome = f"approved, {approval.amount} EGP refunded"
        else:
            outcome = f"approved, but the refund failed: {result.get('error', result.get('message'))}"
    else:
        outcome = "rejected, no money refunded"

    # The decision goes into the conversation as a note, then the agent tells the customer.
    note = DECISION_NOTE.format(approval.id, outcome)
    conversation.messages.append({"role": "user", "content": note})
    result, reply = run_agent(conversation.messages, conversation.customer_id)

    if result != "done":
        # The decision stands even if the agent can't write about it: keep the note so the
        # agent knows later. The supervisor still gets the outcome, with no customer message.
        conversation.messages.append({"role": "user", "content": note})
        reply = None
    # The note (and the agent's message, if any) go to the messages table.
    try:
        conversations.save(conversation)
    except ConversationChanged:
        # A customer message was saved at the same moment. The decision is already made
        # and must not be lost: add just the note to the fresh conversation, so the agent
        # knows about it next time. The supervisor gets the outcome, no customer message.
        fresh = conversations.get(conversation_id)
        fresh.messages.append({"role": "user", "content": note})
        conversations.save(fresh)
        reply = None
    return Decision(approval, refunded, outcome, reply)
