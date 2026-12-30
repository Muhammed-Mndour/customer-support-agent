"""Where conversations are kept: the conversations and messages tables (PostgreSQL)."""

import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import models
from database import Session


@dataclass
class Conversation:
    id: str
    customer_id: int  # its owner, taken from the login token when it is created
    messages: list = field(default_factory=list)  # in the agent's format, sent to the model
    saved: int = 0  # how many of `messages` are already rows in the table


class ConversationChanged(Exception):
    """Another request added messages to this conversation while this one was running
    (two messages sent at the same moment). Nothing from this turn was saved."""


def to_json(value):
    """A message as plain JSON for the JSONB column.

    The agent's list holds more than dicts: the model's reply blocks are SDK objects
    (Claude) or SimpleNamespace blocks (our Gemini adapter). Everything the model sent
    must survive, above all Gemini's thought signature (`extra_content` on a tool call):
    without it the next request with that tool call is refused. Loaded back, the blocks
    are plain dicts, which both providers accept (providers._field reads either).
    """
    if isinstance(value, BaseModel):  # Anthropic SDK blocks are pydantic models
        return to_json(value.model_dump(mode="json", exclude_none=True))
    if isinstance(value, SimpleNamespace):
        # None fields are left out, like the SDK blocks: e.g. no extra_content on Claude.
        return {key: to_json(item) for key, item in vars(value).items() if item is not None}
    if isinstance(value, dict):
        return {key: to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in value]
    return value  # str, int, float, bool, None


class ConversationRepository:
    """Reads and writes conversations in Postgres. One row per message, in order.

    The endpoints only talk to this class, so moving conversations from memory to
    Postgres changed this file alone (plus one save() call after each turn).
    """

    def create(self, customer_id):
        conversation = Conversation(id=f"conv_{uuid.uuid4().hex[:12]}", customer_id=customer_id)
        with Session.begin() as session:
            session.add(models.Conversation(id=conversation.id, customer_id=customer_id))
        return conversation

    def get(self, conversation_id):
        """Return the conversation with all its messages, or None if there is no
        conversation with this id."""
        with Session() as session:
            row = session.get(models.Conversation, conversation_id)
            if row is None:
                return None
            contents = session.scalars(
                select(models.Message.content)
                .where(models.Message.conversation_id == conversation_id)
                .order_by(models.Message.position)
            ).all()
        return Conversation(id=row.id, customer_id=row.customer_id,
                            messages=list(contents), saved=len(contents))

    def save(self, conversation):
        """Write the messages added since the conversation was loaded, in one transaction.

        Each new message gets the next position. If another request already wrote that
        position, the unique rule (conversation_id, position) refuses it and nothing is
        saved: raises ConversationChanged.
        """
        new = conversation.messages[conversation.saved:]
        if not new:
            return
        try:
            with Session.begin() as session:
                session.add_all(
                    models.Message(conversation_id=conversation.id,
                                   position=conversation.saved + offset,
                                   content=to_json(message))
                    for offset, message in enumerate(new))
        except IntegrityError as error:
            raise ConversationChanged() from error
        conversation.saved = len(conversation.messages)


# One for the whole app, like the other repositories.
conversations = ConversationRepository()
