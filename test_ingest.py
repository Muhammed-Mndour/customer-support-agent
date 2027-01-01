"""Check that ingest.py keeps document_chunks equal to the policy files, and only asks
for the embeddings it needs. No Gemini: embed() is faked. Uses support_test.

    python test_ingest.py
"""

import sys
import tempfile
from pathlib import Path

import test_database
test_database.use_test_database()

from sqlalchemy import delete, select  # noqa: E402

import ingest  # noqa: E402
from database import Session  # noqa: E402
from models import EMBEDDING_SIZE, DocumentChunk  # noqa: E402

results = []
asked = []       # every text "Gemini" was asked about since the last run()
model = "fake-1"


def fake_embed(texts, kind, titles=None):
    assert kind == "document" and len(titles) == len(texts)
    asked.extend(texts)
    return [[float(len(text))] * EMBEDDING_SIZE for text in texts]


ingest.embed = fake_embed
ingest.embedding_model = lambda: model


def check(label, got, expected):
    results.append(got == expected)
    print(f"[{'PASS' if got == expected else 'FAIL'}] {label}")
    if got != expected:
        print(f"       got:      {got}\n       expected: {expected}")


def run(folder):
    """One ingest: (added, updated, deleted, unchanged), and the texts that were embedded."""
    asked.clear()
    return tuple(ingest.ingest(folder).values()), list(asked)


def rows():
    with Session() as session:
        return {(row.source, row.section): row for row in session.scalars(select(DocumentChunk))}


def empty_table():
    with Session.begin() as session:
        session.execute(delete(DocumentChunk))


def refused(folder):
    try:
        ingest.ingest(folder)
    except ingest.BadDocument:
        return True
    return False


empty_table()
try:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        warranty, payment = folder / "warranty.md", folder / "payment.md"
        warranty.write_text("# Warranty\n\n## Periods\nAppliances have\n2 years.\n\n## Claims\nAsk us.\n",
                            encoding="utf-8")
        payment.write_text("# Payment\n\n## Methods\nCard or cash.\n", encoding="utf-8")

        check("First run: every section is added", run(folder),
              ((3, 0, 0, 0), ["Card or cash.", "Appliances have 2 years.", "Ask us."]))
        row = rows()["warranty.md", "Periods"]
        check("  ...with its title, heading, text and model",
              (row.document, row.section, row.content, row.embedding_model),
              ("Warranty", "Periods", "Appliances have 2 years.", "fake-1"))
        check("  ...and its OWN vector", row.embedding[0], float(len("Appliances have 2 years.")))
        check("Again with no change: nothing is embedded", run(folder), ((0, 0, 0, 3), []))

        # One section changed, one new, one gone.
        before = rows()["warranty.md", "Periods"].id
        warranty.write_text("# Warranty\n\n## Periods\nAppliances have 3 years.\n\n## Safety\nStop using it.\n",
                            encoding="utf-8")
        check("One changed, one new, one deleted: only the first two are embedded", run(folder),
              ((1, 1, 1, 1), ["Appliances have 3 years.", "Stop using it."]))
        check("  ...the old policy can't be found any more",
              ({key for key in rows()}, rows()["warranty.md", "Periods"].content),
              ({("warranty.md", "Periods"), ("warranty.md", "Safety"), ("payment.md", "Methods")},
               "Appliances have 3 years."))
        check("  ...and the changed section kept its row", rows()["warranty.md", "Periods"].id, before)

        payment.unlink()
        check("A deleted file: its sections are deleted", run(folder), ((0, 0, 1, 2), []))

        model = "fake-2"
        check("Another embedding model: everything is embedded again", run(folder)[0], (0, 2, 0, 0))

        # Gemini down: the table must stay as it was.
        def broken_embed(texts, kind, titles=None):
            raise RuntimeError("Gemini is down")
        ingest.embed = broken_embed
        good = warranty.read_text(encoding="utf-8")
        warranty.write_text(good.replace("3 years", "9 years").split("## Safety")[0], encoding="utf-8")
        try:
            run(folder)
        except RuntimeError:
            pass
        check("Gemini fails: nothing changed, nothing deleted",
              (len(rows()), rows()["warranty.md", "Periods"].content), (2, "Appliances have 3 years."))
        ingest.embed = fake_embed

        # Files that would lose text or mix sections up are refused, and the table stays.
        for label, text in [
            ("no title", "## Periods\nx\n"),
            ("text before the first section", "# Warranty\nImportant!\n\n## Periods\nx\n"),
            ("an empty section", "# Warranty\n\n## Periods\n\n## Claims\nx\n"),
            ("the same heading twice", "# Warranty\n\n## Periods\nx\n\n## Periods\ny\n"),
            ("no sections", "# Warranty\n"),
        ]:
            warranty.write_text(text, encoding="utf-8")
            check(f"A file with {label}: refused", (refused(folder), len(rows())), (True, 2))
        warranty.unlink()
        check("A folder with no files: refused, not 'delete everything'",
              (refused(folder), len(rows())), (True, 2))

    sections = ingest.read_sections(ingest.POLICIES)
    check("The real policy files can all be split", len(sections) > 0, True)
finally:
    empty_table()  # fake vectors must not stay behind

print(f"\n{sum(results)}/{len(results)} checks passed.")
sys.exit(0 if all(results) else 1)
