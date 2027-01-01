"""Fill document_chunks from the store's policy files, so the agent can search them.

    python ingest.py        (or: dev ingest, which runs the migrations first)

Run it after changing anything in docs/policies/. Each "## " section of a file becomes
one row: its text and its embedding. Running it again only touches what changed:

    same text              nothing, no request to Gemini
    changed or new         a new embedding, and the row is updated or added
    gone from the files    the row is deleted, so the agent can't quote an old policy
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from database import Session
from models import DocumentChunk
from providers import embed, embedding_model

POLICIES = Path(__file__).parent / "docs" / "policies"


class BadDocument(Exception):
    """A policy file that can't be split into sections. Nothing was saved."""


@dataclass
class Section:
    source: str     # "warranty.md"
    document: str   # "Warranty", the "# " line
    section: str    # "Warranty periods", the "## " line
    content: str    # the text under it

    @property
    def key(self):
        return self.source, self.section

    @property
    def hash(self):
        """Changes when anything the embedding is made from changes."""
        return hashlib.sha256(f"{self.document}\n{self.section}\n{self.content}".encode()).hexdigest()


# --- Files -> sections ------------------------------------------------------------

def split(source, text):
    """Cut one file at its "## " lines. Anything that would be lost or mixed up is an
    error: text outside a section would never be found, and nobody would notice."""
    before, *parts = re.split(r"^## ", text, flags=re.MULTILINE)
    title = re.fullmatch(r"# (.+)", before.strip())
    if not title:
        raise BadDocument(f"{source}: expected one '# Title' line, then '## ' sections")
    sections = []
    for part in parts:
        heading, _, content = part.partition("\n")
        # Lines are wrapped in the file only to be readable there: join them again.
        content = re.sub(r"(?<!\n)\n(?![\n\-*|])", " ", content.strip())
        if not heading.strip() or not content:
            raise BadDocument(f"{source}: section {heading.strip()!r} is empty")
        sections.append(Section(source, title.group(1).strip(), heading.strip(), content))
    headings = [section.section for section in sections]
    if not sections or len(set(headings)) != len(headings):
        raise BadDocument(f"{source}: no '## ' sections, or two with the same heading")
    return sections


def read_sections(folder):
    files = sorted(Path(folder).glob("*.md"))
    if not files:  # a wrong folder must not look like "every policy was deleted"
        raise BadDocument(f"no .md files in {folder}")
    return [section for file in files
            for section in split(file.name, file.read_text(encoding="utf-8"))]


# --- Sections -> rows -------------------------------------------------------------

def ingest(folder=POLICIES):
    """Make document_chunks match the files. Returns how many rows were added, updated,
    deleted and left alone."""
    model = embedding_model()
    sections = read_sections(folder)

    with Session() as session:
        saved = {(row.source, row.section): (row.content_hash, row.embedding_model)
                 for row in session.execute(select(
                     DocumentChunk.source, DocumentChunk.section,
                     DocumentChunk.content_hash, DocumentChunk.embedding_model))}
    # A row made by another embedding model is out of date too, even with the same text.
    changed = [s for s in sections if saved.get(s.key) != (s.hash, model)]
    gone = saved.keys() - {s.key for s in sections}

    # Ask Gemini before opening the transaction: don't hold the database while waiting.
    vectors = embed([s.content for s in changed], "document",
                    titles=[f"{s.document}, {s.section}" for s in changed])

    with Session.begin() as session:  # all of it, or nothing
        rows = {(row.source, row.section): row for row in session.scalars(select(DocumentChunk))}
        for key in gone & rows.keys():
            session.delete(rows[key])
        for section, vector in zip(changed, vectors, strict=True):
            row = rows.get(section.key)
            if row is None:
                row = DocumentChunk(source=section.source, section=section.section)
                session.add(row)
            row.document = section.document
            row.content = section.content
            row.content_hash = section.hash
            row.embedding_model = model
            row.embedding = vector

    added = sum(s.key not in saved for s in changed)
    return {"added": added, "updated": len(changed) - added, "deleted": len(gone),
            "unchanged": len(sections) - len(changed)}


if __name__ == "__main__":
    result = ingest()
    print("Policy documents: " + ", ".join(f"{count} {what}" for what, count in result.items()))
