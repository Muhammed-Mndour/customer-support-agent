# Customer Support AI Agent

An AI agent that handles customer support for an online store: it tracks orders, cancels them, issues refunds, and hands off to a human, deciding each step on its own. Built from scratch in Python, no agent framework.

## What it does

- **Understands the request** in English or Arabic, and replies in the same language.
- **Picks its own tools**: looks up the customer, lists their orders, tracks shipments, cancels, refunds, or opens a ticket.
- **Chains steps** until it has the answer, with no fixed script.
- **Asks a human** before any refund over 500 EGP.
- **Knows who it's talking to.** Customers log in, and only ever reach their own orders.

## Example

```text
Customer: Why is my order late? My number is 01012345678

  step 1  get_customer_by_phone    -> Mohamed Ali (customer 1)
  step 2  get_orders_for_customer  -> order 1004, Desk Lamp, delayed
  step 3  track_shipment           -> stock delay, new date Nov 13

Agent: Your Desk Lamp (order 1004) is delayed because of a stock
       shortage at the warehouse. It should arrive on November 13.
```

## How it works

```text
customer  ->  agent loop  <->  model (Claude, Gemini or a local Ollama model)
                  |
                  v
                tools  ->  PostgreSQL
                  |
                  +-> refund over 500 EGP: waits for approve / reject
```

- **The model decides, the code executes.** The model only asks for a tool; the loop runs it and sends the result back, until the model answers.
- **Rules live in code, not in the prompt.** A customer can only touch their own orders, shipped orders can't be cancelled, nothing is refunded twice. However the model is persuaded, the tools refuse.
- **A human approves big refunds.** The approval comes from the code running the loop, so the model can't approve itself.

## HTTP API

A FastAPI server with login. Run `dev up` and `dev seed` (see [Database](#database)), then `python -m uvicorn api:app` and open `/docs`.

| Endpoint | Who | What |
| --- | --- | --- |
| `POST /api/v1/auth/register` | anyone | Open a store account |
| `POST /api/v1/auth/login` | anyone | Get a token |
| `GET /api/v1/auth/me` | logged in | Who the token belongs to |
| `POST /api/v1/conversations` | customer | Start a conversation |
| `POST /api/v1/conversations/{id}/messages` | its owner | Talk to the agent |
| `GET /api/v1/conversations/{id}/messages` | owner, supervisor | Read the history |
| `GET /api/v1/approvals?status=pending` | supervisor | Refunds waiting for a decision, oldest first |
| `POST /api/v1/conversations/{id}/approvals/{approval_id}` | supervisor | Approve or reject a big refund |

```bash
# Log in, then send the token with every call
curl -X POST localhost:8000/api/v1/auth/login -H "Content-Type: application/json" \
  -d '{"email": "yasmin@example.com", "password": "12345678"}'
# {"access_token": "eyJhbGci...", "token_type": "bearer"}

# Ask for a refund over 500 EGP: it waits for a supervisor, the chat goes on
curl -X POST localhost:8000/api/v1/conversations/conv_a2de8f7978bb/messages \
  -H "Authorization: Bearer eyJhbGci..." -H "Content-Type: application/json" \
  -d '{"text": "I want a refund for my coffee maker, order 1003"}'
# {"status": "pending_approval", "approval": {"id": "ap_1b41382a0fad", "order_id": 1003, "amount": 1800}, ...}
```

The supervisor then logs in, finds it in `GET /api/v1/approvals`, and approves it. The answer is for the supervisor; the agent's message goes to the customer's chat:

```bash
curl -X POST localhost:8000/api/v1/conversations/conv_a2de8f7978bb/approvals/ap_1b41382a0fad \
  -H "Authorization: Bearer <supervisor token>" -H "Content-Type: application/json" \
  -d '{"decision": "approve"}'
# {"approval": {"id": "ap_1b41382a0fad", "status": "approved", ...}, "refunded": true,
#  "outcome": "approved, 1800 EGP refunded", "customer_message": "Good news! ..."}
```

Test accounts: `mohamed`, `mona`, `mahmoud`, `yasmin`, `karim` `@example.com`, password `12345678`. The supervisor's login lives in `.env`.

**Safe by design**

- The customer id comes from the token, never from the request or the model. Talk the agent into "I'm customer 4" and every tool still runs as you.
- Someone else's conversation looks exactly like one that doesn't exist (404).
- Asking again for a refund that is already waiting returns the same request, so the supervisor sees each order once.
- Two refund requests, or two supervisor decisions, at the same moment: the database lets only one through.
- Passwords are stored as argon2 hashes; tokens are signed and expire after 30 minutes.

`401` no or bad token · `403` wrong role · `404` not found, or not yours · `409` already taken or decided · `422` invalid body · `503` model down

## Database

PostgreSQL 17 with pgvector (ready for the RAG step), in Docker. `dev.ps1` wraps the commands:

```bash
dev up       # start the database (data stays in a Docker volume)
dev seed     # create/update the tables, then load the fake store data
dev psql     # open a SQL prompt
dev down     # stop it
```

- Tables are SQLAlchemy models (`models.py`); every change goes through an Alembic migration (`migrations/`).
- Each conversation message is one row, so chats survive a restart, and Gemini's thought signatures are kept with them.
- Rules the database enforces itself: one account per email (any letter case), at most one pending approval per order, a decision taken only once.

## Code layout

```text
routers/       HTTP only: read the request, pick the status code
   |
services/      the work: log in, run the agent, carry out a decision
   |
repositories/  the data: users, conversations, approvals
```

A service never knows it was called over HTTP, and never sees how the data is stored. The agent itself is in `agent.py`, its tools and rules in `tools.py`.

## Tests

```bash
python test_tools.py   # the tools and their rules, called directly
python test_api.py     # real requests to every endpoint, with a fake model
```

Neither calls a model or needs an API key. They need the database up (`dev up`) and use their own `support_test` database, emptied and refilled on every run, so your data is never touched.

## Evals

Tests check the code. Evals check the **agent**: 22 real customer messages, played against the real model, 3 times each (the model doesn't answer the same way twice).

Each case says what must happen: which tool is called, how many approvals and tickets, what state the orders end in. For what code can't see, a second model acts as a judge and answers one yes/no question, e.g. *"Does the agent offer a refund on an order that hasn't shipped?"* The judge was checked on replies with known answers before it was trusted.

```bash
python evals/run_evals.py          # all cases, 3 trials each (needs a model key)
python evals/run_evals.py 2 15     # only these cases
```

Each run saves a JSON file and a readable report in `evals/results/`.

**Results** (`gemini-3.5-flash-lite`, 3 trials per case):

- First baseline: **20/22** cases pass every trial, 64/66 trials ([report](evals/results/run-20261229-142325.md)). Two real misses: once in 3 the agent offered a refund on a delayed order, and once in 3 it opened a ticket for an injury but forgot the normal refund.
- After two prompt rules for those cases: **22/22**, 66/66 ([report](evals/results/run-20261229-171016.md)). Both fixed, no other case got worse.
