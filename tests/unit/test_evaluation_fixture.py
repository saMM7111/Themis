import json
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
QUESTIONS = [
    (path.stem, question)
    for path in sorted((EVALS / "questions").glob("*.json"))
    for question in json.loads(path.read_text(encoding="utf-8"))
]


@pytest.mark.parametrize(("suite", "question"), QUESTIONS, ids=[question["id"] for _, question in QUESTIONS])
def test_expected_evidence_matches_fixture(suite, question):
    assert question["answerable"] == bool(question["evidence"])
    for evidence in question["evidence"]:
        lines = (EVALS / "fixtures" / suite / evidence["path"]).read_text(
            encoding="utf-8"
        ).splitlines()
        start, end = evidence["start_line"], evidence["end_line"]
        assert 1 <= start <= end <= len(lines)
        assert evidence["contains"] in "\n".join(lines[start - 1 : end])
