"""The supervisor's side: approve or reject a refund that is waiting."""

from fastapi import APIRouter, Depends, HTTPException, status

from dependencies import require_supervisor
from repositories.users import User
from schemas import DecidedApproval, DecisionIn, DecisionOut
from services import approvals as approval_service

router = APIRouter(prefix="/api/v1/conversations/{conversation_id}/approvals")


@router.post("/{approval_id}", response_model=DecisionOut)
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
