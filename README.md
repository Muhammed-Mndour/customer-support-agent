# Customer Support AI Agent

An LLM agent that runs customer support for an online store (tracking, cancelling, refunding, escalating to a human), built **from scratch, with no agent framework**, inside a production-style backend: JWT auth, a layered REST API, PostgreSQL, tests and evals.

The interesting part isn't the chat. It's keeping a model that can be talked into anything inside rules it can't break.

**To run it:** [SETUP.md](SETUP.md)

## Highlights

- **Agent loop from scratch**: tool use, multi-step reasoning and a step limit, on the raw Messages API.
- **Provider-agnostic**: Claude, Gemini or a local Ollama model, switched in `.env`.
- **The model is never trusted**: rules live in the tools, and the customer id comes from the JWT, not the model.
- **Human-in-the-loop that doesn't block**: big refunds wait for a supervisor while the chat goes on.
- **Concurrency handled by the database**: no double refunds or double decisions, even at the same instant.
- **Answers from the store's documents (RAG)**: policy questions are searched with pgvector and answered with their source.
- **Measured**: 178 checks, plus 30 eval cases against the real model, graded by code and an LLM judge.

## Example

```text
Mona: Why is my air fryer late?

  step 1  get_orders_for_customer  -> order 1005, Air Fryer, delayed
  step 2  track_shipment           -> stock delay, new date Jan 3

Agent:  It is still at the warehouse because of a stock delay and should arrive on
        January 3. Since it hasn't shipped, I can cancel it if you prefer.
```

## Architecture

```text
client ──HTTP + JWT──► routers/ ──► services/ ──► agent loop ◄──► model (Claude / Gemini / Ollama)
                                       │              │
                                       ▼              ▼
                                 repositories/      tools  (rules live here)
                                       │              │
                                       └──► PostgreSQL ◄┘  (constraints live here)
```

The model only *asks* for a tool; the loop runs it and sends the result back, until the model answers.

## Hard problems, and how they're solved

**A model can be persuaded to do anything.** So nothing it says is trusted. `refund_order` has no amount parameter, ownership and order state are checked in code, and the API overwrites any `customer_id` the model writes. Before this, 4 of 5 social-engineering tricks got the model to request another customer's orders; after it, all 5 returned only the caller's own.

**A human must approve big refunds, but the chat shouldn't freeze.** The request is stored and the tool answers "pending" at once. When the supervisor decides, the rules are checked again and the agent writes the customer a follow-up.

**Two requests at the same moment.** Checking first and writing after lets both through, so the database decides in one statement:

```sql
UPDATE approvals SET status = 'approved' WHERE id = :id AND status = 'pending';  -- 0 rows = 409
UPDATE orders SET refunded = true WHERE id = :id AND refunded = false;           -- money moves once
```

A partial unique index allows one pending approval per order, and a unique `(conversation_id, position)` keeps two turns from interleaving.

**State the model needs.** Gemini refuses a request if a tool call lost its *thought signature*. The adapter and the message store keep it, so a conversation survives a server restart and carries on.

**A wrong answer from RAG: bad search, or bad reading?** The search is measured alone first: for 30 questions written the way customers talk, the right section is in the top 3 every time (26 sections, so a small test). What was left were the model's own mistakes: it got "within 30 days" wrong, so the code now works that out, and it turned a policy's silence into a "no", which is rarer now but not gone.

**"Is the agent good?" has no unit test.** Each eval case runs 3 times and states what must happen (tools, approvals, tickets, order state). What code can't see goes to an LLM judge, which was first checked against known answers (13/13; a smaller model scored 10/13 and wasn't used).

## Security

- **argon2** passwords; unknown emails still check a dummy hash, so timing doesn't reveal accounts.
- **JWT** (HS256, 30 min) with the algorithm pinned, so `"alg": "none"` and edited tokens fail.
- Someone else's conversation returns **404, not 403**, so ids can't be probed.

## Tests and evals

- **178 checks** on the tools, every endpoint and the policy search, with a fake model and fake embeddings, on their own `support_test` database.
- **30 eval cases** (normal requests, edge cases, store policies, an injury claim, off-topic, impersonation, prompt injection), 3 trials each, `gemini-3.5-flash-lite`:

| Run | Cases passing every trial | Trials |
| --- | --- | --- |
| First baseline ([report](evals/results/run-20261229-142325.md)) | 20/22 | 64/66 |
| After two prompt rules ([report](evals/results/run-20261229-171016.md)) | 22/22 | 66/66 |
| After moving to PostgreSQL ([report](evals/results/run-20261230-133727.md)) | 21/22 | 65/66 |
| After RAG ([report](evals/results/run-20270102-100110.md)) | 21/22 | 65/66 |

The 8 policy cases, written before the RAG code:

| Run | Cases passing every trial | Trials |
| --- | --- | --- |
| Without RAG ([report](evals/results/run-20270101-102216.md)) | 0/8 | 0/24 |
| With RAG ([report](evals/results/run-20270102-094843.md)) | 7/8 | 21/24 |

The prompt rules fixed both baseline misses with no regressions. The one miss after PostgreSQL isn't new: the agent once *said* it sent a refund for approval without calling the tool (the case passed 5/5 re-run alone). Catching claims with no matching tool call is a planned guardrail.

The miss after RAG is more serious: asked to refund a delayed order, the agent once cancelled it and refunded it without asking first. It didn't happen in 10 more runs of that case, but an action nobody asked for should be stopped by code, so it is on the guardrails list too. The policy case that fails is about buying extra warranty: the reply says the policies don't mention it, but not that the agent doesn't know, and it doesn't offer a human.

## Tech stack

Python · FastAPI · Pydantic · SQLAlchemy 2 · Alembic · PostgreSQL 17 + pgvector · Docker · PyJWT · argon2 · Claude / Gemini / Ollama

## Roadmap

- [x] Agent loop, tools, human approval
- [x] REST API, JWT auth and roles, layered code
- [x] Evals with a validated LLM judge
- [x] PostgreSQL, Alembic and pgvector
- [x] **RAG**: policy answers with sources, measured against the baseline
- [ ] **Observability**: tokens, latency, cost and tool calls per request
- [ ] **Guardrails**: prompt injection, data leaks, claims without a tool call, actions nobody asked for
- [ ] **Ship it**: Docker image, deploy, rate limiting
