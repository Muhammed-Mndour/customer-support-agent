"""Check search.py on a few made-up rows. No Gemini: embed() is faked. Uses support_test.

    python test_search.py
"""

import sys

import test_database
test_database.use_test_database()

from sqlalchemy import delete  # noqa: E402

import search  # noqa: E402
from database import Session  # noqa: E402
from models import EMBEDDING_SIZE, DocumentChunk  # noqa: E402

results = []
asked = []


def vector(x, y):
    return [float(x), float(y)] + [0.0] * (EMBEDDING_SIZE - 2)


def fake_embed(texts, kind, titles=None):
    asked.append((texts, kind))
    return [vector(1, 0)]


search.embed = fake_embed
search.embedding_model = lambda: "fake-1"


def check(label, got, expected):
    results.append(got == expected)
    print(f"[{'PASS' if got == expected else 'FAIL'}] {label}")
    if got != expected:
        print(f"       got:      {got}\n       expected: {expected}")


def empty_table():
    with Session.begin() as session:
        session.execute(delete(DocumentChunk))


def found(**options):
    return [row["section"] for row in search.search("a question", **options)]


empty_table()
try:
    check("Empty table: no results", found(), [])
    with Session.begin() as session:
        for section, numbers, model in [("far", vector(0, 1), "fake-1"),
                                        ("closest", vector(10, 1), "fake-1"),
                                        ("second", vector(1, 1), "fake-1"),
                                        ("third", vector(1, 2), "fake-1"),
                                        ("other model", vector(1, 0), "fake-2")]:
            session.add(DocumentChunk(source="x.md", document="X", section=section,
                                      content=f"text of {section}", content_hash="-",
                                      embedding_model=model, embedding=numbers))
    check("The 3 closest, closest first", found(), ["closest", "second", "third"])
    check("k changes how many", found(k=1), ["closest"])
    check("Rows of another embedding model are never returned", found(k=10),
          ["closest", "second", "third", "far"])
    first = search.search("a question")[0]
    check("A result has what the agent needs",
          (first["document"], first["section"], first["content"]),
          ("X", "closest", "text of closest"))
    check("The question is embedded as a query, not as a document", asked[-1],
          (["a question"], "query"))
finally:
    empty_table()  # made-up rows must not stay behind

print(f"\n{sum(results)}/{len(results)} checks passed.")
sys.exit(0 if all(results) else 1)
