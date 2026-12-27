"""The shape of every request and response body (Pydantic models)."""

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

import tools


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class RegisterIn(BaseModel):
    # No role here: every account made by register is a customer. A "role" sent
    # anyway is dropped, like any unknown field.
    name: str = Field(min_length=1, max_length=100)
    phone: str
    email: EmailStr
    # Max length: argon2 has no limit, but hashing a huge password on purpose would
    # keep the server busy.
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("name can't be blank")
        return value

    @field_validator("phone")
    @classmethod
    def egyptian_mobile(cls, value):
        """Store it the way the tools look it up: '+20 100 111 2233' -> '01001112233'."""
        phone = tools.normalize_phone(value)
        if not re.fullmatch(r"01\d{9}", phone):
            raise ValueError("must be an Egyptian mobile number, like 01001112233")
        return phone


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # send it as "Authorization: Bearer <token>"


class UserOut(BaseModel):
    """What the API may show about an account. No password_hash, ever."""
    id: int
    email: str
    role: Literal["customer", "supervisor"]
    customer_id: int | None  # None for the supervisor


class ConversationCreated(BaseModel):
    id: str


class MessageIn(BaseModel):
    # No customer_id: who is writing comes from the login token and the conversation.
    # A customer_id sent anyway is ignored (Pydantic drops unknown fields).
    text: str = Field(min_length=1)


class ApprovalOut(BaseModel):
    id: str
    action: Literal["refund"] = "refund"
    order_id: int
    amount: int


class MessageReply(BaseModel):
    status: Literal["done", "failed", "pending_approval"]
    reply: str
    approval: ApprovalOut | None = None  # only when status is "pending_approval"


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]


class DecidedApproval(ApprovalOut):
    status: Literal["approved", "rejected"]


class DecisionOut(BaseModel):
    """What the supervisor gets back. Written for the supervisor, not the customer."""
    approval: DecidedApproval
    refunded: bool
    outcome: str  # written by the code, e.g. "approved, 1800 EGP refunded"
    customer_message: str | None  # what the agent told the customer; None if it couldn't


class ApprovalListItem(ApprovalOut):
    conversation_id: str  # needed to decide it, and to read the chat first
    customer_id: int
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime


class ApprovalList(BaseModel):
    approvals: list[ApprovalListItem]  # oldest first
    total: int  # how many match, even if limit cut the list short


class HistoryMessage(BaseModel):
    role: Literal["customer", "agent"]
    text: str


class ConversationHistory(BaseModel):
    conversation_id: str
    messages: list[HistoryMessage]
