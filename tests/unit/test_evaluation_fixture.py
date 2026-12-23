import json
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
QUESTIONS = [
    (source, question)
    for source, questions in (
        [(EVALS / "fixtures" / path.stem, path) for path in sorted((EVALS / "questions").glob("*.json"))]
        + [(path.parent / "source", path) for path in sorted((EVALS / "heldout").glob("*/questions.json"))]
    )
    for question in json.loads(questions.read_text(encoding="utf-8"))
]


@pytest.mark.parametrize(("source", "question"), QUESTIONS, ids=[question["id"] for _, question in QUESTIONS])
def test_expected_evidence_matches_fixture(source, question):
    assert question["answerable"] == bool(question["evidence"])
    for evidence in question["evidence"]:
        lines = (source / evidence["path"]).read_text(
            encoding="utf-8"
        ).splitlines()
        start, end = evidence["start_line"], evidence["end_line"]
        assert 1 <= start <= end <= len(lines)
        assert evidence["contains"] in "\n".join(lines[start - 1 : end])
