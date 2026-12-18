from uuid import uuid4

from app.document_graph import LOCAL_MODEL, build_graph
from app.search import SearchHit


def test_resume_from_retrieval_checkpoint_does_not_retrieve_again():
    hit = SearchHit(
        id=uuid4(), path="README.md", language="Markdown", start_line=2, end_line=2,
        symbol="Install", kind="heading", content="Install dependencies with pip.", score=1,
    )
    state = {
        "next_step": "write", "audience": "developer", "model": LOCAL_MODEL,
        "commit_sha": "a" * 40, "evidence": [[hit.model_dump(mode="json")], [], []],
    }
    results = list(build_graph().stream(state, stream_mode="updates"))
    assert [next(iter(update)) for update in results] == ["write", "verify"]
    sections = results[-1]["verify"]["sections"]
    assert sections[0]["title"] == "Setup and tests"
    assert sections[0]["claims"][0]["citation"]["quote"] == hit.content
    assert sections[1]["limitation"]
