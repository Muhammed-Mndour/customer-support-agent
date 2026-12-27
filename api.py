"""HTTP API for the support agent: creates the app and connects the endpoints.

Run:  python -m uvicorn api:app --reload
Docs: http://localhost:8000/docs

A request goes routers/ (HTTP) -> services/ (the work) -> repositories/ (the data).
"""

from fastapi import FastAPI

from routers import approvals, auth, conversations

app = FastAPI(title="Customer Support Agent API")
app.include_router(auth.router)
app.include_router(conversations.router)
app.include_router(approvals.router)
