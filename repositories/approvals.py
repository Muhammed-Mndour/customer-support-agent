"""Where refund approval requests are kept."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal


@dataclass
class Approval:
    """A refund over the limit, waiting for a supervisor."""
    id: str
    conversation_id: str
    customer_id: int
    order_id: int
    amount: int
    status: Literal["pending", "approved", "rejected"] = "pending"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class ApprovalRepository:
    """Keeps approval requests in memory, apart from conversations, so a supervisor
    screen can later list every pending request across all conversations."""

    def __init__(self):
        self._approvals = {}

    def create(self, conversation_id, customer_id, order_id, amount):
        approval = Approval(id=f"ap_{uuid.uuid4().hex[:12]}", conversation_id=conversation_id,
                            customer_id=customer_id, order_id=order_id, amount=amount)
        self._approvals[approval.id] = approval
        return approval

    def get(self, approval_id):
        """Return the approval, or None if there is no approval with this id."""
        return self._approvals.get(approval_id)

    def find_pending(self, order_id):
        """The request still waiting for this order, or None."""
        for approval in self._approvals.values():
            if approval.order_id == order_id and approval.status == "pending":
                return approval
        return None

    def list_by_status(self, status):
        """Every approval with this status, oldest first."""
        found = [a for a in self._approvals.values() if a.status == status]
        return sorted(found, key=lambda a: a.created_at)

    def delete(self, approval_id):
        self._approvals.pop(approval_id, None)


# One for the whole app: every request must see the same data.
approvals = ApprovalRepository()
