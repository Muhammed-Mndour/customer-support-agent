"""Where conversations are kept."""

import uuid
from dataclasses import dataclass, field


@dataclass
class Conversation:
    id: str
    customer_id: int  # its owner, taken from the login token when it is created
    messages: list = field(default_factory=list)  # in the agent's format, sent to the model


class ConversationRepository:
    """Keeps conversations in memory, so they are lost when the server restarts.

    The endpoints only talk to this class, so Block 3 can store conversations in
    Postgres by changing this class alone.
    """

    def __init__(self):
        self._conversations = {}

    def create(self, customer_id):
        conversation = Conversation(id=f"conv_{uuid.uuid4().hex[:12]}", customer_id=customer_id)
        self._conversations[conversation.id] = conversation
        return conversation

    def get(self, conversation_id):
        """Return the conversation, or None if there is no conversation with this id."""
        return self._conversations.get(conversation_id)


# One for the whole app: every request must see the same data.
conversations = ConversationRepository()
