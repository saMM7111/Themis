from evals.run import Evidence, evidence_recall, reciprocal_rank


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
