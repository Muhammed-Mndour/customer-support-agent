"""A customer's conversations with the agent."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from dependencies import get_current_user, require_customer
from repositories.users import User
from schemas import ApprovalOut, ConversationCreated, ConversationHistory, MessageIn, MessageReply
from services import conversations as conversation_service

router = APIRouter(prefix="/api/v1/conversations")

NOT_FOUND = "Conversation not found"


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ConversationCreated)
def create_conversation(customer: User = Depends(require_customer)):
    # The owner comes from the token, never from the request body.
    conversation = conversation_service.create(customer.customer_id)
    return ConversationCreated(id=conversation.id)


@router.post("/{conversation_id}/messages", response_model=MessageReply)
def send_message(conversation_id: str, message: MessageIn,
                 customer: User = Depends(require_customer)):
    try:
        reply = conversation_service.send_message(conversation_id, customer.customer_id, message.text)
    except conversation_service.ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    except conversation_service.ModelUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The model is not available right now")
    except conversation_service.ConversationChanged:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "The conversation changed while this message was answered; send it again")

    approval = None
    if reply.approval:
        approval = ApprovalOut(id=reply.approval.id, order_id=reply.approval.order_id,
                               amount=reply.approval.amount)
    return MessageReply(status=reply.status, reply=reply.text, approval=approval)


@router.get("/{conversation_id}/messages", response_model=ConversationHistory)
def get_messages(conversation_id: str, limit: int = Query(50, ge=1, le=200),
                 user: User = Depends(get_current_user)):
    try:
        messages = conversation_service.history(conversation_id, user, limit)
    except conversation_service.ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    return ConversationHistory(conversation_id=conversation_id, messages=messages)
