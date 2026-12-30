"""Where refund approval requests are kept: the approvals table (PostgreSQL)."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

import models
from database import Session


@dataclass
class Approval:
    """A refund over the limit, waiting for a supervisor.

    A plain copy of the row, like repositories.users.User: the rest of the app gets
    data, not something tied to a database session.
    """
    id: str
    conversation_id: str
    customer_id: int
    order_id: int
    amount: int
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime


def _to_approval(row):
    if row is None:
        return None
    return Approval(id=row.id, conversation_id=row.conversation_id, customer_id=row.customer_id,
                    order_id=row.order_id, amount=row.amount, status=row.status,
                    created_at=row.created_at)


class ApprovalRepository:
    """Reads and writes approval requests in Postgres, apart from conversations, so a
    supervisor can list every pending request across all conversations."""

    def create_or_get_pending(self, conversation_id, customer_id, order_id, amount):
        """Record a new request for this order, or return the one already waiting.

        Returns (approval, created). The table allows ONE pending request per order
        (the partial unique index uq_approvals_one_pending_per_order), so even two
        requests at the same instant end up with the same approval.
        """
        waiting = self.find_pending(order_id)
        if waiting is not None:
            return waiting, False
        try:
            with Session.begin() as session:
                row = models.Approval(id=f"ap_{uuid.uuid4().hex[:12]}",
                                      conversation_id=conversation_id, customer_id=customer_id,
                                      order_id=order_id, amount=amount)
                session.add(row)
                session.flush()          # INSERT now: Postgres fills status and created_at
                session.refresh(row)     # read them back
                return _to_approval(row), True
        except IntegrityError:
            # Another request made one between our check and our INSERT: use theirs.
            return self.find_pending(order_id), False

    def get(self, approval_id):
        """Return the approval, or None if there is no approval with this id."""
        with Session() as session:
            return _to_approval(session.get(models.Approval, approval_id))

    def find_pending(self, order_id):
        """The request still waiting for this order, or None."""
        with Session() as session:
            return _to_approval(session.scalar(select(models.Approval).where(
                models.Approval.order_id == order_id, models.Approval.status == "pending")))

    def list_by_status(self, status, limit):
        """The oldest `limit` approvals with this status, and how many there are in all."""
        with Session() as session:
            rows = session.scalars(
                select(models.Approval).where(models.Approval.status == status)
                .order_by(models.Approval.created_at, models.Approval.id).limit(limit)
            ).all()
            total = session.scalar(select(func.count()).select_from(models.Approval)
                                   .where(models.Approval.status == status))
        return [_to_approval(row) for row in rows], total

    def decide(self, approval_id, status):
        """Move a pending request to "approved" or "rejected", in ONE statement.

        Returns True if this call decided it, False if it was no longer pending (another
        supervisor decided it first, even a millisecond before). Reading the status and
        then writing it would let two supervisors both see "pending".
        """
        with Session.begin() as session:
            changed = session.execute(
                update(models.Approval)
                .where(models.Approval.id == approval_id, models.Approval.status == "pending")
                .values(status=status)
            ).rowcount
        return changed == 1

    def delete(self, approval_id):
        with Session.begin() as session:
            row = session.get(models.Approval, approval_id)
            if row is not None:
                session.delete(row)


# One for the whole app, like the other repositories.
approvals = ApprovalRepository()
