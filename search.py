"""Search the store's policies: a question in, the closest sections out.

    search("Can I swap my shoes for a bigger size?")
    # [{"document": "Returns and refunds", "section": "Exchanges", "content": "...", "distance": 0.27}, ...]

The question becomes a vector (Gemini), then Postgres sorts the saved sections by how
close their vectors are to it. ingest.py fills the table. How often the right section
is found is measured by evals/run_retrieval.py.
"""

from sqlalchemy import select

from database import Session
from models import DocumentChunk
from providers import embed, embedding_model

TOP_K = 3  # more than 1: the right section is sometimes second, and the agent reads them all


def search(question, k=TOP_K):
    """The k sections closest to the question, closest first."""
    return closest(embed([question], "query")[0], k)


def closest(vector, k=TOP_K):
    """The same, for a question that is already a vector."""
    distance = DocumentChunk.embedding.cosine_distance(vector)  # <=> in SQL; smaller is closer
    query = (select(DocumentChunk.document, DocumentChunk.section, DocumentChunk.content,
                    distance.label("distance"))
             # Vectors of two models can't be compared: only rows made by the current one.
             .where(DocumentChunk.embedding_model == embedding_model())
             .order_by(distance)
             .limit(k))
    with Session() as session:
        return [dict(row._mapping) for row in session.execute(query)]
