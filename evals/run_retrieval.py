"""Measure the policy search alone, without the agent: is the right section found?

    python evals/run_retrieval.py

recall@1: how often the right section came first. recall@3: how often it was in the
first 3, which is what the agent will read. One or two requests to Gemini in all (the
questions go together), so run it after every change to the documents or the search.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import test_database  # noqa: E402
test_database.use_test_database()

from ingest import ingest, read_sections, POLICIES  # noqa: E402
from providers import embed, embedding_model  # noqa: E402
from retrieval_cases import QUESTIONS  # noqa: E402
from search import TOP_K, closest  # noqa: E402

names = {section.section for section in read_sections(POLICIES)}
unknown = {right for _, rights in QUESTIONS for right in rights} - names
if unknown:  # a renamed heading would look like a search that fails
    sys.exit(f"retrieval_cases.py names sections that don't exist: {sorted(unknown)}")
untested = names - {right for _, rights in QUESTIONS for right in rights}
if untested:
    print(f"Warning: no question for {sorted(untested)}\n")

ingest()
first = top = 0
for (question, rights), vector in zip(QUESTIONS, embed([q for q, _ in QUESTIONS], "query"),
                                      strict=True):
    rows = closest(vector, len(names))
    rank = next(i for i, row in enumerate(rows, 1) if row["section"] in rights)
    first += rank == 1
    top += rank <= TOP_K
    mark = "  " if rank == 1 else "~ " if rank <= TOP_K else "X "
    print(f"{mark}#{rank:<2} {question}")
    if rank > 1:
        print(f"       right: {' / '.join(rights)}")
        for i, row in enumerate(rows[:max(rank, TOP_K)][:5], 1):
            print(f"       {i}. {row['distance']:.3f}  {row['section']}")

total = len(QUESTIONS)
print(f"\n{embedding_model()}, {total} questions, {len(names)} sections")
print(f"recall@1: {first}/{total} = {first / total:.0%}")
print(f"recall@{TOP_K}: {top}/{total} = {top / total:.0%}")
