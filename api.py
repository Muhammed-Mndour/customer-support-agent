"""HTTP API for the support agent (Block 1, login from Block 2).

Run:  python -m uvicorn api:app --reload
Docs: http://localhost:8000/docs
"""

import re

from fastapi import Depends, FastAPI, HTTPException, Query, status

import agent  # importing it also loads .env (model, base URL, key)
import auth
import tools
from dependencies import get_current_user, require_customer, require_supervisor
from providers import MODEL_ERRORS, make_client
from repositories.approvals import approvals
from repositories.conversations import conversations
from repositories.users import AlreadyRegistered, User, users
from schemas import (
    ApprovalOut,
    ConversationCreated,
    ConversationHistory,
    DecisionIn,
    HistoryMessage,
    LoginIn,
    MessageIn,
    MessageReply,
    RegisterIn,
    TokenOut,
    UserOut,
)

app = FastAPI(title="Customer Support Agent API")

# One connection to the model for the whole app, like the repositories.
model_client = make_client()  # Claude, Ollama or Gemini, from .env


# --- Internal messages and what the customer saw ---------------------------------------

CUSTOMER_TAG = "[customer_id: {}]\n"                       # added to each customer message
CUSTOMER_TAG_PATTERN = re.compile(r"^\[customer_id: \d+\]\n")   # and removed for the history
DECISION_NOTE = "[supervisor decision on {}: {}]"              # written by the system, not the customer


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
                visible.append(HistoryMessage(role="customer",
                                              text=CUSTOMER_TAG_PATTERN.sub("", content)))
            continue
        if any(_field(block, "type") == "tool_use" for block in content):
            continue  # the agent asking for a tool, not talking to the customer
        text = "\n".join(_field(block, "text") for block in content
                         if _field(block, "type") == "text")
        if text:
            visible.append(HistoryMessage(role="agent", text=text))
    return visible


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


# --- Endpoints ---------------------------------------------------------------------

LOGIN_FAILED = "Invalid email or password"  # one message for every failure


@app.post("/api/v1/auth/register", status_code=status.HTTP_201_CREATED, response_model=UserOut)
def register(body: RegisterIn):
    """Open a store account: a new customer with no orders yet, who can log in at once.
    Returns the account only; the customer then logs in to get a token."""
    email = body.email.lower()
    if users.get_by_email(email) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    # Hash before opening the transaction: it's slow on purpose, and the database
    # shouldn't wait on it.
    password_hash = auth.hash_password(body.password)
    try:
        user = users.create_customer(body.name, body.phone, email, password_hash)
    except AlreadyRegistered as taken:
        # The phone, or the email if someone registered it a moment ago.
        raise HTTPException(status.HTTP_409_CONFLICT, f"{taken.args[0].capitalize()} already registered")
    return UserOut(id=user.id, email=user.email, role=user.role, customer_id=user.customer_id)


@app.post("/api/v1/auth/login", response_model=TokenOut)
def login(credentials: LoginIn):
    """Check the email and password once, and hand back a token for the next requests."""
    user = users.get_by_email(credentials.email)
    # Always run the (slow, on purpose) password check, even for an unknown email, so
    # the reply takes the same time and doesn't reveal which emails have an account.
    password_hash = user.password_hash if user else auth.DUMMY_PASSWORD_HASH
    password_ok = auth.verify_password(credentials.password, password_hash)
    if user is None or not password_ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, LOGIN_FAILED,
                            headers={"WWW-Authenticate": "Bearer"})
    return TokenOut(access_token=auth.create_access_token(user.id, user.role))


@app.get("/api/v1/auth/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """Who owns this token. Apps call it on start: 200 -> logged in, 401 -> show login."""
    return UserOut(id=user.id, email=user.email, role=user.role, customer_id=user.customer_id)


@app.post(
    "/api/v1/conversations",
    status_code=status.HTTP_201_CREATED,
    response_model=ConversationCreated,
)
def create_conversation(customer: User = Depends(require_customer)):
    # The owner comes from the token, never from the request body.
    conversation = conversations.create(customer.customer_id)
    return ConversationCreated(id=conversation.id)


@app.post(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=MessageReply,
)
def send_message(conversation_id: str, message: MessageIn,
                 customer: User = Depends(require_customer)):
    conversation = conversations.get(conversation_id)
    # Someone else's conversation gets the same 404 as one that doesn't exist, so the
    # reply doesn't confirm that it exists.
    if conversation is None or conversation.customer_id != customer.customer_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")

    # Big refunds are recorded as approval requests instead of waiting for a person.
    created = []

    def request_approval(details):
        approval = approvals.create(conversation.id, conversation.customer_id,
                                    details["order_id"], details["amount_egp"])
        created.append(approval)
        return approval.id

    # The agent loop adds its tool calls and answer to this same list, and the list
    # lives inside the stored conversation, so they are saved without another call.
    # Tell the model who is writing, so it doesn't have to ask for a phone number.
    # The id is the conversation's owner, which came from the login token.
    conversation.messages.append({"role": "user",
                                  "content": CUSTOMER_TAG.format(conversation.customer_id) + message.text})
    result, reply = run_agent(conversation.messages, conversation.customer_id, request_approval)

    if result != "done":
        for approval in created:  # the turn was undone, so its requests go too
            approvals.delete(approval.id)
    if result == "unavailable":
        # The model itself couldn't be reached: our dependency is down, not the request.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The model is not available right now")
    if result == "failed":
        return MessageReply(status="failed", reply=reply)

    if created:
        approval = created[-1]
        return MessageReply(status="pending_approval", reply=reply,
                            approval=ApprovalOut(id=approval.id, order_id=approval.order_id,
                                                 amount=approval.amount))
    return MessageReply(status="done", reply=reply)


@app.get(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=ConversationHistory,
)
def get_messages(conversation_id: str, limit: int = Query(50, ge=1, le=200),
                 user: User = Depends(get_current_user)):
    conversation = conversations.get(conversation_id)
    # The owner may read it, and so may the supervisor (to see what the customer said
    # before deciding a refund). Any other customer gets the same 404 as a missing one.
    may_read = conversation is not None and (
        user.role == "supervisor" or conversation.customer_id == user.customer_id
    )
    if not may_read:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return ConversationHistory(
        conversation_id=conversation.id,
        messages=visible_messages(conversation.messages)[-limit:],  # the latest ones
    )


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
