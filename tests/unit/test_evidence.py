from uuid import uuid4

from app.evidence import DraftAnswer, DraftClaim, cite, local_answer, validate_draft
from app.search import SearchHit


def example_hit():
    return SearchHit(
        id=uuid4(), path="queue_rules.py", language="Python", start_line=8, end_line=9,
        symbol="can_auto_close", kind="function", score=1,
        content="def can_auto_close(days):\r\n    return days >= 7",
    )


def test_local_answer_never_claims_more_than_an_excerpt():
    hit = example_hit()
    assert local_answer("Where is can_auto_close?", [hit], "a" * 40).claims
    unknown = local_answer("Which Slack channel gets a notification?", [hit], "a" * 40)
    assert not unknown.claims
    assert "does not establish" in unknown.limitations[0]


def test_verifies_quote_and_calculates_original_line_range():
    hit = example_hit()
    valid = cite(hit, "a" * 40, "return days >= 7")
    assert (valid.start_line, valid.end_line) == (9, 9)
    draft = DraftAnswer(claims=[
        DraftClaim(text="Closes after seven days", source=1, quote="return days >= 7"),
        DraftClaim(text="Closes after eight days", source=1, quote="return days >= 8"),
        DraftClaim(text="Wrong evidence scope", source=2, quote="return days >= 7"),
    ])
    assert [item.text for item in validate_draft(draft, [hit], "a" * 40)] == ["Closes after seven days"]
