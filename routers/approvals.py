"""The supervisor's side: see the refunds that are waiting, approve or reject them."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from dependencies import require_supervisor
from repositories.users import User
from schemas import ApprovalList, ApprovalListItem, DecidedApproval, DecisionIn, DecisionOut
from services import approvals as approval_service

# Only "/api/v1": the list covers all conversations, deciding is inside one.
router = APIRouter(prefix="/api/v1")


@router.get("/approvals", response_model=ApprovalList)
def list_approvals(approval_status: Literal["pending", "approved", "rejected"] = Query("pending", alias="status"),
                   limit: int = Query(50, ge=1, le=200),
                   supervisor: User = Depends(require_supervisor)):
    found, total = approval_service.list_by_status(approval_status, limit)
    return ApprovalList(
        approvals=[ApprovalListItem(id=a.id, order_id=a.order_id, amount=a.amount,
                                    conversation_id=a.conversation_id, customer_id=a.customer_id,
                                    status=a.status, created_at=a.created_at) for a in found],
        total=total,
    )


@router.post("/conversations/{conversation_id}/approvals/{approval_id}", response_model=DecisionOut)
def decide_approval(conversation_id: str, approval_id: str, body: DecisionIn,
                    supervisor: User = Depends(require_supervisor)):
    try:
        decision = approval_service.decide(conversation_id, approval_id, body.decision)
    except approval_service.ApprovalNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such approval request")
    except approval_service.AlreadyDecided as decided:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already {decided.args[0]}")
    approval = decision.approval
    return DecisionOut(
        approval=DecidedApproval(id=approval.id, order_id=approval.order_id,
                                 amount=approval.amount, status=approval.status),
        refunded=decision.refunded,
        outcome=decision.outcome,
        customer_message=decision.customer_message,
    )
