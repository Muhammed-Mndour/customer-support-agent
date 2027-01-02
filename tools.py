"""The agent's tools: plain functions over the store's tables in PostgreSQL, plus
the schemas the model reads.

Every tool returns a dict. Problems come back as {"error": "..."} instead of
raising, so the model can read what went wrong and decide what to do next.

Each tool opens its own short Session: `with Session() as session` to read,
`with Session.begin() as session` to change data (commit at the end of the block,
roll back if anything inside raises).
"""

import re
from datetime import date, timedelta

from sqlalchemy import select, update

from database import Session
from models import Customer, Order, Ticket
from providers import EmbeddingError
from search import search

REFUND_APPROVAL_LIMIT = 500  # refunds above this amount (EGP) need a human
# Same number as docs/policies/returns-and-refunds.md: change both together.
RETURN_WINDOW_DAYS = 30  # a delivered order can be refunded until this many days later


def normalize_phone(phone):
    """Accept '010 1234 5678', '+201012345678', etc. and return '01012345678'.
    Also used by the API's register, so a phone is stored the way the tools look it up."""
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("20") and len(digits) == 12:
        digits = "0" + digits[2:]
    return digits


def _iso(day):
    """A date as the model reads it ('2026-12-20'), or None."""
    return day.isoformat() if day is not None else None


def _find_order(session, customer_id, order_id, lock=False):
    """Return the order only if it belongs to this customer, otherwise None.

    The same answer for "doesn't exist" and "belongs to someone else", so a
    customer can't use the agent to discover other people's order numbers.

    lock=True (SELECT ... FOR UPDATE) holds the row until the transaction ends, so
    two requests changing the same order at the same time take turns.
    """
    query = select(Order).where(Order.id == order_id, Order.customer_id == customer_id)
    if lock:
        query = query.with_for_update()
    return session.scalar(query)


ORDER_NOT_FOUND = "No order with this number was found for this customer."


# --- Read-only tools ---------------------------------------------------------

def get_customer_by_phone(phone):
    with Session() as session:
        customer = session.scalar(select(Customer).where(Customer.phone == normalize_phone(phone)))
    if customer is None:
        return {"error": f"No customer found with phone number {phone}."}
    return {"customer_id": customer.id, "name": customer.name, "phone": customer.phone}


def get_orders_for_customer(customer_id):
    with Session() as session:
        if session.get(Customer, customer_id) is None:
            return {"error": f"No customer with id {customer_id}."}
        orders = session.scalars(
            select(Order).where(Order.customer_id == customer_id)
            .order_by(Order.order_date.desc(), Order.id.desc())
        ).all()
    return {
        "customer_id": customer_id,
        "orders": [
            {
                "order_id": order.id,
                "item": order.item,
                "amount_egp": order.amount,
                "status": order.status,
                "order_date": _iso(order.order_date),
                "refunded": order.refunded,
            }
            for order in orders
        ],
    }


def track_shipment(customer_id, order_id):
    with Session() as session:
        order = _find_order(session, customer_id, order_id)
    if order is None:
        return {"error": ORDER_NOT_FOUND}

    # Fake carrier details, derived from the order id so they stay stable.
    tracking = {
        "order_id": order_id,
        "status": order.status,
        "carrier": "Bosta" if order_id % 2 else "Aramex",
        "tracking_number": f"EG{order_id}{order.customer_id:03d}",
    }
    status = order.status
    if status == "delivered":
        last_day = order.expected_delivery + timedelta(days=RETURN_WINDOW_DAYS)
        tracking["delivered_on"] = _iso(order.expected_delivery)
        # Worked out here, not by the model: it gets date arithmetic wrong sometimes.
        tracking["last_day_to_return"] = _iso(last_day)
        tracking["can_still_be_returned"] = date.today() <= last_day and not order.refunded
        tracking["details"] = "Delivered to the customer."
    elif status == "shipped":
        tracking["expected_delivery"] = _iso(order.expected_delivery)
        tracking["details"] = "Left the warehouse and is on its way."
    elif status == "delayed":
        tracking["original_expected_delivery"] = _iso(order.order_date + timedelta(days=5))
        tracking["new_expected_delivery"] = _iso(order.expected_delivery)
        tracking["details"] = "Still at the warehouse because of a stock delay. Not shipped yet."
    else:  # cancelled
        del tracking["carrier"], tracking["tracking_number"]
        tracking["details"] = "The order was cancelled, so there is no shipment."
    return tracking


# --- Tools that change data --------------------------------------------------

def cancel_order(customer_id, order_id):
    with Session.begin() as session:  # commits at the end of the block
        order = _find_order(session, customer_id, order_id, lock=True)
        if order is None:
            return {"error": ORDER_NOT_FOUND}
        if order.status != "delayed":
            return {
                "error": f"Cannot cancel order {order_id}: its status is "
                         f"'{order.status}'. Only orders that have not shipped yet "
                         "(status 'delayed') can be cancelled."
            }
        order.status = "cancelled"       # the Session turns these two lines into an UPDATE
        order.expected_delivery = None
    return {
        "success": True,
        "order_id": order_id,
        "new_status": "cancelled",
        "note": "The order is cancelled. No refund was made yet; the customer can ask for one.",
    }


def refund_order(customer_id, order_id, approve_refund=None, request_approval=None,
                 requested_on=None):
    """Refund an order. Refunds above REFUND_APPROVAL_LIMIT need a human.

    The code running the agent loop says how that human is reached; the model never
    can, so it has no way to approve its own refund:
    - approve_refund(details) -> True/False asks now and waits for the answer
      (a y/n question in the terminal, buttons on the web page).
    - request_approval(details) -> approval id records the request for later and
      returns at once (the HTTP API: a supervisor decides in another request).

    requested_on is the day the customer asked, today if not given. A supervisor may
    decide days later, and a request made in time must not expire while it waits.
    """
    with Session() as session:
        order = _find_order(session, customer_id, order_id)
        if order is None:
            return {"error": ORDER_NOT_FOUND}
        if order.refunded:
            return {"error": f"Order {order_id} has already been refunded."}
        if order.status not in ("delivered", "cancelled"):
            return {
                "error": f"Cannot refund order {order_id}: its status is "
                         f"'{order.status}'. Only delivered or cancelled orders "
                         "can be refunded."
            }
        # For a delivered order, expected_delivery is the day it arrived. A cancelled
        # order never arrived, so it has no deadline.
        if order.status == "delivered":
            last_day = order.expected_delivery + timedelta(days=RETURN_WINDOW_DAYS)
            if (requested_on or date.today()) > last_day:
                return {
                    "error": f"Cannot refund order {order_id}: it was delivered on "
                             f"{_iso(order.expected_delivery)}, and refunds are only possible "
                             f"within {RETURN_WINDOW_DAYS} days of delivery (until {_iso(last_day)})."
                }
        customer_name = session.get(Customer, customer_id).name
    # The session is closed here: don't hold the database while a human decides.

    needs_approval = order.amount > REFUND_APPROVAL_LIMIT
    if needs_approval:
        details = {
            "order_id": order_id,
            "customer": customer_name,
            "item": order.item,
            "amount_egp": order.amount,
        }
        # Every refund result starts with "refunded": true/false. A plain boolean is
        # much harder for a small model to misread than a sentence about refunds.
        if request_approval is not None:
            approval_id = request_approval(details)
            return {
                "refunded": False,
                "status": "pending_approval",
                "order_id": order_id,
                "amount_egp": order.amount,
                "approval_id": approval_id,
                "message": "No money was refunded yet. The refund was sent to a supervisor "
                           "for approval; the customer will be told when they decide.",
            }
        if approve_refund is None:
            return {
                "refunded": False,
                "status": "approval_required",
                "order_id": order_id,
                "amount_egp": order.amount,
                "message": f"No money was refunded. Refunds above {REFUND_APPROVAL_LIMIT} EGP "
                           "need a supervisor, and none is available right now.",
            }
        approved = approve_refund(details)
        if not approved:
            return {
                "refunded": False,
                "status": "rejected",
                "order_id": order_id,
                "amount_egp": order.amount,
                "message": "A human supervisor rejected this refund. No money was refunded.",
            }

    with Session.begin() as session:
        # "AND refunded = false": if another request refunded this order since the
        # check above (e.g. while a human was deciding), this changes no row.
        changed = session.execute(
            update(Order).where(Order.id == order_id, Order.refunded.is_(False))
            .values(refunded=True)
        ).rowcount
    if changed == 0:
        return {"error": f"Order {order_id} has already been refunded."}
    return {
        "refunded": True,
        "status": "refunded",
        "order_id": order_id,
        "amount_egp": order.amount,
        "approved_by_supervisor": needs_approval,
        "message": f"{order.amount} EGP was refunded to the customer.",
    }


def escalate_to_human(reason, customer_id=None):
    if not reason.strip():
        return {"error": "A reason is required to open a ticket."}
    with Session.begin() as session:
        if customer_id is not None and session.get(Customer, customer_id) is None:
            return {"error": f"No customer with id {customer_id}."}
        ticket = Ticket(customer_id=customer_id, reason=reason.strip())
        session.add(ticket)
        session.flush()  # sends the INSERT now, so Postgres gives the ticket its id
        ticket_id = ticket.id
    return {
        "success": True,
        "ticket_id": ticket_id,
        "note": "A human agent will follow up with the customer.",
    }


def search_policies(question):
    """The policy sections closest to the question (docs/policies/, see search.py)."""
    if not question.strip():
        return {"error": "A question is required to search the policies."}
    try:
        sections = search(question)
    except EmbeddingError:
        sections = []
    if not sections:  # Gemini is down, or nobody ran ingest.py: either way, no answer now
        return {"error": "The store policies can't be searched right now."}
    return {"sections": [{"document": s["document"], "section": s["section"], "text": s["content"]}
                         for s in sections],
            "note": "These are the closest sections, not always an answer. Look for the "
                    "sentence that is about exactly what was asked. If there is none, the "
                    "policies are silent on it: tell the customer you don't have information "
                    "about it. Never write that the store does not offer, support or allow "
                    "something unless a sentence here says so."}


# --- What the model sees -----------------------------------------------------
# The model never sees the code above, only these names, descriptions and
# input schemas. The descriptions are prompts: they decide when a tool is used.

CUSTOMER_ID = {"type": "integer", "description": "The customer_id returned by get_customer_by_phone."}
ORDER_ID = {"type": "integer", "description": "The order number, e.g. 1004."}

TOOLS = [
    {
        "name": "get_customer_by_phone",
        "description": "Look up a customer by their phone number. Call this first whenever "
                       "the customer gives a phone number, before any order tool, because "
                       "every other tool needs the customer_id it returns.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string", "description": "Egyptian phone number, e.g. 01012345678."},
            },
            "required": ["phone"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_orders_for_customer",
        "description": "List all of a customer's orders with item, amount, status and the day "
                       "each was ordered (order_date). It does not say when an order was "
                       "delivered: track_shipment does. "
                       "Call this when the customer asks about their orders, or when you "
                       "need to find which order they mean.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": CUSTOMER_ID},
            "required": ["customer_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "track_shipment",
        "description": "Get the shipping status, carrier and expected delivery date of one "
                       "order, or the day it was delivered. Call this when the customer "
                       "asks where an order is or when it will arrive, and whenever the "
                       "answer depends on the delivery date (returns, warranty).",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": CUSTOMER_ID, "order_id": ORDER_ID},
            "required": ["customer_id", "order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_order",
        "description": "Cancel an order that has not shipped yet. Only call this when the "
                       "customer clearly asks to cancel a specific order. The tool refuses "
                       "orders that have already shipped or been delivered.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": CUSTOMER_ID, "order_id": ORDER_ID},
            "required": ["customer_id", "order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "refund_order",
        "description": "Refund a delivered or cancelled order. Only call this when the "
                       "customer clearly asks for their money back for a specific order. "
                       f"Refunds above {REFUND_APPROVAL_LIMIT} EGP need a supervisor: "
                       "the result says whether the refund was made, rejected, or sent "
                       "to a supervisor and still waiting.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer_id": CUSTOMER_ID, "order_id": ORDER_ID},
            "required": ["customer_id", "order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_policies",
        "description": "Search the store's written policies: returns and exchanges, refund "
                       "times, delivery times and fees, missed deliveries, payment methods, "
                       "cash on delivery, invoices, warranty. Call this for every question "
                       "about how the store works or what it offers or allows, before "
                       "answering. It knows nothing about a customer's own orders: for those, "
                       "use the order tools, or both.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "What to look for, as one full question, "
                                                              "e.g. How long is the warranty on a coffee maker?"},
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_human",
        "description": "Open a ticket for a human support agent. Call this when the customer "
                       "asks for a human, is very upset, reports an injury, health or safety "
                       "problem caused by a product, asks for compensation beyond refunding "
                       "the amount they paid, or has any other problem none of the other "
                       "tools can solve. A broken or wrong item alone is not a reason: offer "
                       "a refund first. Never for questions unrelated to the store or the "
                       "customer's orders. Only a ticket from this tool reaches a human: "
                       "telling the customer you will connect them does nothing by itself.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "A short summary of the problem for the human agent."},
                "customer_id": {"type": "integer", "description": "The customer_id, if the customer has been identified."},
            },
            "required": ["reason"],
            "additionalProperties": False,
        },
    },
]

TOOL_FUNCTIONS = {
    "get_customer_by_phone": get_customer_by_phone,
    "get_orders_for_customer": get_orders_for_customer,
    "track_shipment": track_shipment,
    "cancel_order": cancel_order,
    "refund_order": refund_order,
    "search_policies": search_policies,
    "escalate_to_human": escalate_to_human,
}

# The policies are the same for everyone: this tool takes no customer_id.
TOOLS_WITHOUT_CUSTOMER = {"search_policies"}


def run_tool(name, tool_input, approve_refund=None, request_approval=None, customer_id=None):
    """Run a tool by name with the arguments the model chose. Used by the agent loop.

    approve_refund and request_approval come from the code running the loop, not
    from the model, and only refund_order receives them. requested_on is passed here
    too, so a model that invents one gets an error, not a longer return window.

    customer_id also comes from the code, when it already knows who the customer is
    (the HTTP API, from the login token). Then the model can't choose it: whatever
    customer_id the model wrote is replaced, so a customer who talks the model into
    "I'm customer 4" still only reaches their own orders. And the phone lookup is
    refused, since it would only reveal other customers. Without customer_id (terminal,
    web page) the customer is found by phone and the model's choice is used, as before.
    """
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        return {"error": f"Unknown tool: {name}"}
    if customer_id is not None and name not in TOOLS_WITHOUT_CUSTOMER:
        if name == "get_customer_by_phone":
            return {"error": "The customer is already identified. Use their own customer_id."}
        # A new dict: the model's own request stays as it wrote it in the conversation.
        tool_input = {**tool_input, "customer_id": customer_id}
    try:
        if name == "refund_order":
            return function(**tool_input, approve_refund=approve_refund,
                            request_approval=request_approval, requested_on=None)
        return function(**tool_input)
    except Exception as exc:  # a bug in a tool must not crash the whole conversation
        return {"error": f"The tool failed: {exc}"}
