"""HTTP API for the support agent (Block 1, login from Block 2).

Run:  python -m uvicorn api:app --reload
Docs: http://localhost:8000/docs
"""

from fastapi import Depends, FastAPI, HTTPException, status

import tools
from dependencies import require_supervisor
from repositories.approvals import approvals
from repositories.conversations import conversations
from repositories.users import User
from routers import auth as auth_router
from routers import conversations as conversations_router
from schemas import DecisionIn, MessageReply
from services.agent_runner import run_agent

app = FastAPI(title="Customer Support Agent API")
app.include_router(auth_router.router)
app.include_router(conversations_router.router)

DECISION_NOTE = "[supervisor decision on {}: {}]"              # written by the system, not the customer


@app.post(
    "/api/v1/conversations/{conversation_id}/approvals/{approval_id}",
    response_model=MessageReply,
)
def decide_approval(conversation_id: str, approval_id: str, body: DecisionIn,
                    supervisor: User = Depends(require_supervisor)):
    # Only a supervisor gets here, for any customer's conversation (no ownership check).
    conversation = conversations.get(conversation_id)
    approval = approvals.get(approval_id)
    if conversation is None or approval is None or approval.conversation_id != conversation_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such approval request")
    if approval.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already {approval.status}")

    # Carry out the decision before anything else, and record it, so a second request
    # gets 409 even if the agent fails below.
    if body.decision == "approve":
        approval.status = "approved"
        # The rules are checked again now: ownership, order state, not refunded twice.
        result = tools.refund_order(approval.customer_id, approval.order_id,
                                    approve_refund=lambda details: True)
        if result.get("refunded"):
            outcome = f"approved, {approval.amount} EGP refunded"
        else:
            outcome = f"approved, but the refund failed: {result.get('error', result.get('message'))}"
    else:
        approval.status = "rejected"
        outcome = "rejected, no money refunded"

    # The decision goes into the conversation as a note, then the agent tells the customer.
    note = DECISION_NOTE.format(approval.id, outcome)
    conversation.messages.append({"role": "user", "content": note})
    result, reply = run_agent(conversation.messages, conversation.customer_id)

    if result != "done":
        # The decision stands even if the agent can't write about it: keep the note so the
        # agent knows later, and answer with the decision itself.
        conversation.messages.append({"role": "user", "content": note})
        return MessageReply(status="failed", reply=f"Supervisor decision: {outcome}.")
    return MessageReply(status="done", reply=reply)
