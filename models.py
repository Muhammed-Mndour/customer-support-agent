"""The tables in PostgreSQL, written once in Python.

Alembic reads these classes to write the migrations (migrations/versions/), and
the repositories will use them to read and write rows.

Three groups of tables:
- the fake store: customers, orders, tickets (filled by seed.py)
- the app: users, conversations, messages, approvals
- the policy search: document_chunks (filled from docs/policies/)
"""

from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (CheckConstraint, Date, DateTime, ForeignKey, Index, MetaData, String,
                        Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_SIZE = 768  # numbers per embedding: providers.embed() asks for this many

# Fixed names for constraints and indexes, so every migration names them the same way
# (Alembic needs a name to drop or change one later).
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def created_at_column():
    """When the row was made: set by Postgres, stored with its time zone (UTC)."""
    return mapped_column(DateTime(timezone=True), server_default=func.now())


# --- The fake store -------------------------------------------------------------

class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(20), unique=True)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("status IN ('delivered', 'shipped', 'delayed', 'cancelled')",
                        name="status"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    item: Mapped[str] = mapped_column(String(200))
    amount: Mapped[int]                                   # in Egyptian pounds
    status: Mapped[str] = mapped_column(String(20))
    order_date: Mapped[date] = mapped_column(Date)
    expected_delivery: Mapped[date | None] = mapped_column(Date)   # none for cancelled orders
    refunded: Mapped[bool] = mapped_column(server_default=text("false"))


class Ticket(Base):
    """A request passed to a human."""
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))  # none if unknown
    reason: Mapped[str]
    created_at: Mapped[datetime] = created_at_column()


# --- The app --------------------------------------------------------------------

class User(Base):
    """Who can log in. A customer is someone who bought; a user has a password.
    A supervisor is a user but not a customer."""
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('customer', 'supervisor')", name="role"),
        # a customer account points to a customer; a supervisor account does not
        CheckConstraint("(role = 'customer') = (customer_id IS NOT NULL)",
                        name="customer_id_matches_role"),
        # Mona@x.com and mona@x.com are the same account
        Index("uq_users_email_lower", func.lower(text("email")), unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str]                            # never the password itself
    role: Mapped[str] = mapped_column(String(20))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"),
                                                    unique=True)   # one account per customer
    created_at: Mapped[datetime] = created_at_column()


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)   # "conv_" + 12 hex chars
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)  # owner
    created_at: Mapped[datetime] = created_at_column()


class Message(Base):
    """One message of a conversation, exactly as the agent sends it to the model:
    {"role": ..., "content": ...}, where content can hold text, tool calls, tool
    results and Gemini's thought signatures. Kept as JSONB, one row per message."""
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "position", name="uq_messages_conversation_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"))
    position: Mapped[int]                                 # 0, 1, 2 ... order in the conversation
    content: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_column()


class Approval(Base):
    """A refund over the limit, waiting for a supervisor."""
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        # At most ONE pending request per order, checked by the database itself, so two
        # requests at the same instant can't both get in.
        Index("uq_approvals_one_pending_per_order", "order_id", unique=True,
              postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)   # "ap_" + 12 hex chars
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"))
    amount: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    created_at: Mapped[datetime] = created_at_column()


# --- The policy search ------------------------------------------------------------

class DocumentChunk(Base):
    """One section of a policy document: a heading and the text under it, with the
    numbers that describe its meaning. A question is answered from the closest rows.

    No vector index: with this few rows Postgres compares the question with all of them
    at once, and the result is exact. An HNSW index is faster on many thousands of rows,
    but approximate.
    """
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("source", "section", name="uq_document_chunks_source_section"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(200))        # the file: "warranty.md"
    document: Mapped[str] = mapped_column(String(200))      # its title: "Warranty"
    section: Mapped[str] = mapped_column(String(200))       # the heading: "Warranty periods"
    content: Mapped[str] = mapped_column(Text)              # what the agent reads
    content_hash: Mapped[str] = mapped_column(String(64))   # changes when the text changes
    # Vectors of two models can't be compared, so each row says which one made it.
    embedding_model: Mapped[str] = mapped_column(String(100))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_SIZE))
    created_at: Mapped[datetime] = created_at_column()
