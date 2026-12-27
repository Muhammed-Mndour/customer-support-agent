"""Where refund approval requests are kept."""

import uuid
from dataclasses import dataclass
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

    def delete(self, approval_id):
        self._approvals.pop(approval_id, None)


# One for the whole app: every request must see the same data.
approvals = ApprovalRepository()
