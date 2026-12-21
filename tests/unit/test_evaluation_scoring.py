from evals.run import Evidence, evidence_recall, reciprocal_rank, source_matches


def test_cross_file_recall_counts_only_ranges_that_contain_the_gold_evidence():
    gold = [
        Evidence(path="app/main.py", start_line=4, end_line=6),
        Evidence(path="app/rules.py", start_line=10, end_line=11),
    ]
    hits = [
        {"path": "app/main.py", "start_line": 5, "end_line": 7},
        {"path": "app/rules.py", "start_line": 8, "end_line": 12},
        {"path": "another/rules.py", "start_line": 10, "end_line": 11},
    ]
    assert evidence_recall(hits, gold) == 0.5
    assert reciprocal_rank(hits, gold) == 0.5


def test_quote_must_match_the_claimed_source_lines_and_commit():
    commit = "a" * 40
    source = {"path": "app.py", "content": "repeated\nfirst line\n    repeated\nlast line"}
    citation = {
        "path": source["path"], "start_line": 2, "end_line": 3,
        "quote": "first line\n    repeated", "commit_sha": commit,
    }
    assert source_matches(citation, source, commit)
    assert not source_matches({**citation, "start_line": 1, "end_line": 2}, source, commit)
    assert not source_matches({**citation, "quote": "repeated"}, source, commit)
    assert not source_matches(citation, source, "b" * 40)
