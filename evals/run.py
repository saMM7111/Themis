"""Measure search and citation behavior against labeled questions."""

import argparse
import json
import os
from math import ceil
from pathlib import Path
from statistics import mean
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, model_validator


class Evidence(BaseModel):
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def ordered_lines(self):
        if self.end_line < self.start_line:
            raise ValueError("evidence end_line must be at least start_line")
        return self


class Case(BaseModel):
    id: str
    question: str = Field(min_length=1, max_length=300)
    answerable: bool
    evidence: list[Evidence]

    @model_validator(mode="after")
    def consistent_evidence(self):
        if self.answerable != bool(self.evidence):
            raise ValueError("answerable cases must supply evidence and unanswerable cases must have none")
        return self


def covers(actual: dict, expected: Evidence) -> bool:
    return (
        actual["path"] == expected.path
        and actual["start_line"] <= expected.start_line
        and actual["end_line"] >= expected.end_line
    )


def evidence_recall(results: list[dict], expected: list[Evidence]) -> float:
    return mean(any(covers(result, evidence) for result in results) for evidence in expected)


def reciprocal_rank(results: list[dict], expected: list[Evidence]) -> float:
    return next((
        1 / rank for rank, result in enumerate(results, start=1)
        if any(covers(result, evidence) for evidence in expected)
    ), 0.0)


def source_matches(citation: dict, source: dict, commit: str) -> bool:
    lines = source["content"].split("\n")
    first, last = citation["start_line"], citation["end_line"]
    quote = citation["quote"]
    return (
        source["path"] == citation["path"]
        and citation["commit_sha"] == commit
        and 1 <= first <= last <= len(lines)
        and bool(quote.strip()) and quote.count("\n") == last - first
        and quote in "\n".join(lines[first - 1:last])
    )


def run_suite(
    client: httpx.Client, cases: list[Case], repository: str, snapshot: str, mode: str, limit: int,
    questions: bool,
) -> dict:
    scope = {"repository_id": repository, "snapshot_id": snapshot}
    records = []
    sources = {}
    for case in cases:
        started = perf_counter()
        response = client.post("/search", json={**scope, "query": case.question, "mode": mode, "limit": limit})
        response.raise_for_status()
        search = response.json()
        if search["snapshot_id"] != snapshot:
            raise ValueError("Search returned a different snapshot")
        evidence = case.evidence
        record = {
            "id": case.id, "answerable": case.answerable, "mode": search["mode"],
            "retrieval_ms": round((perf_counter() - started) * 1000, 2),
            "recall": evidence_recall(search["hits"], evidence) if evidence else None,
            "reciprocal_rank": reciprocal_rank(search["hits"], evidence) if evidence else None,
        }
        if questions:
            created = client.post("/conversations", json=scope)
            created.raise_for_status()
            identity = created.json()["id"]
            started = perf_counter()
            answered = client.post(f"/conversations/{identity}/messages", json={
                "request_id": str(uuid4()), "text": case.question,
            })
            answered.raise_for_status()
            answer_ms = round((perf_counter() - started) * 1000, 2)
            answer = answered.json()["answer"]
            citations = [claim["citation"] for claim in answer["claims"]]
            for citation in citations:
                path = citation["path"]
                if path not in sources:
                    response = client.get(f"/repositories/{repository}/files", params={
                        "path": path, "snapshot_id": snapshot,
                    })
                    response.raise_for_status()
                    sources[path] = response.json()
                if not source_matches(citation, sources[path], search["commit_sha"]):
                    raise ValueError(f"Invalid source citation in case {case.id}: {path}")
            record.update({
                "answer_mode": answer["mode"],
                "answer_ms": answer_ms,
                "abstained": not bool(citations),
                "citations_verified": len(citations),
                "citation_recall": evidence_recall(citations, evidence) if evidence else None,
            })
        records.append(record)

    def average(field):
        values = [row[field] for row in records if row.get(field) is not None]
        return round(mean(values), 4) if values else None

    def p95(field):
        values = sorted(row[field] for row in records if field in row)
        return values[ceil(0.95 * len(values)) - 1] if values else None

    unknown = [row["abstained"] for row in records if questions and not row["answerable"]]
    return {
        "repository_id": repository,
        "snapshot_id": snapshot,
        "commit_sha": search["commit_sha"],
        "requested_retrieval_mode": mode,
        "observed_retrieval_modes": sorted({row["mode"] for row in records}),
        "cases": len(records),
        "k": limit,
        "recall_at_k": average("recall"),
        "mean_reciprocal_rank": average("reciprocal_rank"),
        "citation_recall": average("citation_recall"),
        "unanswerable_abstention_rate": round(mean(unknown), 4) if unknown else None,
        "p95_retrieval_ms": p95("retrieval_ms"),
        "p95_answer_ms": p95("answer_ms"),
        "citations_verified": sum(row.get("citations_verified", 0) for row in records),
        "results": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", type=Path)
    parser.add_argument("--repository", required=True, type=UUID)
    parser.add_argument("--snapshot", required=True, type=UUID)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=("lexical", "hybrid"), default="lexical")
    parser.add_argument("--limit", type=int, choices=range(1, 31), default=10)
    parser.add_argument("--qa", action="store_true", help="Measure answers too. Creates one chat per case.")
    args = parser.parse_args()
    token = os.environ.get("THEMIS_EVAL_TOKEN")
    if not token:
        parser.error("set THEMIS_EVAL_TOKEN to a bearer token for the repository owner")
    cases = [Case.model_validate(case) for case in json.loads(args.questions.read_text(encoding="utf-8"))]
    if not cases or len({case.id for case in cases}) != len(cases):
        parser.error("supply at least one case and use unique case IDs")
    with httpx.Client(base_url=args.api, headers={"Authorization": f"Bearer {token}"}, timeout=60) as client:
        report = run_suite(client, cases, str(args.repository), str(args.snapshot), args.mode, args.limit, args.qa)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
