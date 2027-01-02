# Setup

How to run the project on your machine. For what it is and how it works, see the [README](README.md).

## 1. Requirements

- Python 3.12
- Docker Desktop (runs PostgreSQL)
- A model key: Gemini (free tier), Claude, or a local model through Ollama (no key)

```bash
pip install -r requirements.txt
```

## 2. `.env`

Copy `.env.example` to `.env` and fill it in. `.env` is never committed.

| Value | What it is |
| --- | --- |
| Model (one of 3 options) | Claude, a local Ollama model, or Gemini through `providers.py` |
| `JWT_SECRET` | Signs the login tokens: `python -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `SUPERVISOR_EMAIL`, `SUPERVISOR_PASSWORD` | The supervisor's login (staff, not a store customer) |
| `POSTGRES_PASSWORD` | The database password: `python -c "import secrets; print(secrets.token_urlsafe(24))"` |
| `DATABASE_URL` | Where the app connects. Use `127.0.0.1`, not `localhost` |
| `TEST_DATABASE_URL` | The tests' own database. Its name must end in `_test` |

## 3. The database

PostgreSQL 17 with pgvector, in Docker. `dev.ps1` (PowerShell) wraps the commands:

```powershell
.\dev.ps1 up       # start it, wait until it is ready
.\dev.ps1 seed     # create/update the tables (Alembic), then load the fake store data
.\dev.ps1 ingest   # read docs/policies/ into the table the agent searches (needs a Gemini key)
.\dev.ps1 psql     # a SQL prompt inside the database
.\dev.ps1 status   # is it running?
.\dev.ps1 down     # stop it (the data stays in a Docker volume)
```

Without PowerShell: `docker compose up -d`, then `python -m alembic upgrade head` and `python seed.py`
and `python ingest.py`. Run `ingest` again after changing a policy file: only the changed
sections are sent to Gemini.

`seed` empties every table except the policy search first, so it is also the way back to a clean state after
testing (cancelled orders, refunds, chats). Development only.

To browse it in a client like DBeaver: host `127.0.0.1`, port `5432`, database
`support`, user `support`, and the password from `.env`.

## 4. Run the API

```bash
python -m uvicorn api:app --port 8000
```

Open `http://localhost:8000/docs` (Swagger):

1. `POST /api/v1/auth/login` with a test account, copy the `access_token`.
2. Click **Authorize**, paste the token.
3. `POST /api/v1/conversations`, then send messages to it.

Test accounts: `mohamed`, `mona`, `mahmoud`, `yasmin`, `karim` `@example.com`, password
`12345678`. The supervisor's login is the one in `.env`.

## 5. A full refund flow with curl

```bash
# Yasmin logs in
curl -X POST localhost:8000/api/v1/auth/login -H "Content-Type: application/json" \
  -d '{"email": "yasmin@example.com", "password": "12345678"}'
# {"access_token": "eyJhbGci...", "token_type": "bearer"}

# She opens a conversation and asks for a refund over 500 EGP: it waits for a supervisor
curl -X POST localhost:8000/api/v1/conversations -H "Authorization: Bearer eyJhbGci..."
# {"id": "conv_a2de8f7978bb"}
curl -X POST localhost:8000/api/v1/conversations/conv_a2de8f7978bb/messages \
  -H "Authorization: Bearer eyJhbGci..." -H "Content-Type: application/json" \
  -d '{"text": "I want a refund for my coffee maker, order 1003"}'
# {"status": "pending_approval", "approval": {"id": "ap_1b41382a0fad", "order_id": 1003, "amount": 1800}, ...}

# The supervisor logs in, lists what is waiting, and approves it
curl localhost:8000/api/v1/approvals -H "Authorization: Bearer <supervisor token>"
curl -X POST localhost:8000/api/v1/conversations/conv_a2de8f7978bb/approvals/ap_1b41382a0fad \
  -H "Authorization: Bearer <supervisor token>" -H "Content-Type: application/json" \
  -d '{"decision": "approve"}'
# {"approval": {"id": "ap_1b41382a0fad", "status": "approved", ...}, "refunded": true,
#  "outcome": "approved, 1800 EGP refunded", "customer_message": "Good news! ..."}
```

Errors: `401` no or bad token · `403` wrong role · `404` not found, or not yours ·
`409` already taken or decided · `422` invalid body · `503` model down.

## 6. The web page

An older chat page that shows every step the agent takes, live:

```bash
python -m streamlit run app.py     # http://localhost:8501
```

It talks to the agent directly, without the API or a login. Its "reset data" button
runs the seed.

## 7. Tests and evals

```bash
python test_tools.py           # the tools and their rules, called directly
python test_api.py             # real requests to every endpoint, with a fake model
python test_ingest.py          # policy files -> search table, with a fake Gemini
python test_search.py          # the policy search, with a fake Gemini
```

They need the database up but no model key. They use `support_test`, emptied and
refilled on every run, so your data in `support` is never touched.

```bash
python evals/run_evals.py          # 30 cases x 3 trials against the real model
python evals/run_evals.py 2 15     # only these cases
python evals/run_evals.py --trials 1 15
```

The policy search is measured alone, without the agent (a few seconds, needs a Gemini key):

```bash
python evals/run_retrieval.py      # 30 questions: is the right section in the first 3?
```

A full run is about 350 model requests (Gemini's free tier allows 500 a day). Each
run saves a JSON file and a readable report in `evals/results/`.
