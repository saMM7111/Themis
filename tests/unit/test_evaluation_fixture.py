import json
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
QUESTIONS = json.loads((EVALS / "questions" / "support_queue.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("question", QUESTIONS, ids=[question["id"] for question in QUESTIONS])
def test_expected_evidence_matches_fixture(question):
    assert question["answerable"] == bool(question["evidence"])
    for evidence in question["evidence"]:
        lines = (EVALS / "fixtures" / "support_queue" / evidence["path"]).read_text(
            encoding="utf-8"
        ).splitlines()
        start, end = evidence["start_line"], evidence["end_line"]
        assert 1 <= start <= end <= len(lines)
        assert evidence["contains"] in "\n".join(lines[start - 1 : end])
