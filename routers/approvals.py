"""The supervisor's side: approve or reject a refund that is waiting."""

from fastapi import APIRouter, Depends, HTTPException, status

from dependencies import require_supervisor
from repositories.users import User
from schemas import DecisionIn, MessageReply
from services import approvals as approval_service

router = APIRouter(prefix="/api/v1/conversations/{conversation_id}/approvals")


@router.post("/{approval_id}", response_model=MessageReply)
def decide_approval(conversation_id: str, approval_id: str, body: DecisionIn,
                    supervisor: User = Depends(require_supervisor)):
    try:
        reply = approval_service.decide(conversation_id, approval_id, body.decision)
    except approval_service.ApprovalNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such approval request")
    except approval_service.AlreadyDecided as decided:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already {decided.args[0]}")
    return MessageReply(status=reply.status, reply=reply.text)
