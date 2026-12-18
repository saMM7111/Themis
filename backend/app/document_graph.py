from typing import Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db import get_engine
from app.evidence import (
    EVIDENCE_RULES, DraftAnswer, DraftClaim, SupportedClaim, evidence_payload, evidence_pool,
    question_terms, review_support, validate_draft,
)
from app.generation import structured_response
from app.models import Snapshot
from app.search import SearchHit, search_snapshot

Audience = Literal["developer", "product", "lead"]
TEMPLATE = "repository-guide-v1"
LOCAL_MODEL = "source-excerpts"
AUDIENCES = {"developer": "Developer", "product": "Product manager", "lead": "Tech lead"}
SECTIONS = {
    "developer": [
        ("Setup and tests", "install setup dependencies requirements pytest npm tests"),
        ("Modules and API", "modules routes router API function class endpoint"),
        ("Extension points", "interface extension config configuration plugin integration"),
    ],
    "product": [
        ("Capabilities", "features overview usage functionality examples"),
        ("User flows and rules", "user validation required limit default error results"),
        ("Integrations and limitations", "integration supports limitations error external services"),
    ],
    "lead": [
        ("Architecture and boundaries", "architecture module package service interface worker database"),
        ("Data flow and dependencies", "request input output schema serialize encode decode storage dependency"),
        ("Operational risks", "failure exception error timeout retry security logging deployment monitoring"),
    ],
}


class DocumentSection(BaseModel):
    title: str
    claims: list[SupportedClaim]
    limitation: str | None


class SectionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    section: int
    claims: list[DraftClaim]


class GuideDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[SectionDraft]


class GraphState(TypedDict, total=False):
    snapshot_id: str
    index_generation_id: str
    commit_sha: str
    audience: Audience
    model: str
    next_step: str
    evidence: list[list[dict]]
    draft: dict
    sections: list[dict]


def retrieve(state: GraphState) -> dict:
    scope = []
    with Session(get_engine()) as database:
        snapshot = database.get(Snapshot, UUID(state["snapshot_id"]))
        if snapshot is None:
            raise ValueError("Document snapshot no longer exists")
        for _, topic in SECTIONS[state["audience"]]:
            results = search_snapshot(
                database, snapshot, topic, limit=20, index_generation_id=UUID(state["index_generation_id"]),
            )
            terms = question_terms(topic)
            overlap = [
                (hit, len(terms & question_terms(f"{hit.path} {hit.symbol or ''} {hit.content}")))
                for hit in results.hits
            ]
            relevant = [hit for hit, count in overlap if count >= 2]
            if not relevant:
                relevant = [hit for hit, count in overlap if count == 1]
            pool = evidence_pool(database, snapshot, relevant)[:3]
            scope.append([hit.model_dump(mode="json") for hit in pool])
    return {"evidence": scope, "next_step": "write"}


def write(state: GraphState) -> dict:
    pools = [[SearchHit.model_validate(hit) for hit in pool] for pool in state["evidence"]]
    if state["model"] == LOCAL_MODEL:
        draft = GuideDraft(sections=[
            SectionDraft(section=index, claims=[
                DraftClaim(text=f"Source excerpt from {hit.path}", source=number, quote=hit.content)
                for number, hit in enumerate(pool[:2], start=1)
            ])
            for index, pool in enumerate(pools, start=1)
        ])
    else:
        draft = structured_response(
            EVIDENCE_RULES + " Draft the repository guide for the requested audience. Use only "
            "the evidence for that section. Number sections and sources from one as supplied. "
            "Return up to three claims per section, each with a short, exact source quote. "
            "Skip unsupported claims.",
            {"audience": AUDIENCES[state["audience"]], "sections": [
                {"section": index, "title": title, "evidence": evidence_payload(pool)}
                for index, ((title, _), pool) in enumerate(zip(
                    SECTIONS[state["audience"]], pools, strict=True
                ), start=1)
            ]},
            GuideDraft, model=state["model"],
        )
    return {"draft": draft.model_dump(mode="json"), "next_step": "verify"}


def verify(state: GraphState) -> dict:
    draft = GuideDraft.model_validate(state["draft"])
    plans = SECTIONS[state["audience"]]
    claims_by_section: list[list[SupportedClaim]] = [[] for _ in plans]
    for entry in draft.sections[:len(plans)]:
        if not 1 <= entry.section <= len(plans):
            continue
        index = entry.section - 1
        hits = [SearchHit.model_validate(hit) for hit in state["evidence"][index]]
        claims_by_section[index] = validate_draft(
            DraftAnswer(claims=entry.claims[:4]), hits, state["commit_sha"],
        )

    if state["model"] != LOCAL_MODEL:
        kept = {id(item) for item in review_support([
            item for section in claims_by_section for item in section
        ], model=state["model"])}
        claims_by_section = [[item for item in part if id(item) in kept] for part in claims_by_section]
    sections = [
        DocumentSection(
            title=title, claims=claims,
            limitation=None if claims else "The indexed source did not establish this section.",
        ).model_dump(mode="json")
        for (title, _), claims in zip(plans, claims_by_section, strict=True)
    ]
    return {"sections": sections, "next_step": "complete"}


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("write", write)
    graph.add_node("verify", verify)
    graph.add_conditional_edges(START, lambda state: state["next_step"], ["retrieve", "write", "verify"])
    graph.add_edge("retrieve", "write")
    graph.add_edge("write", "verify")
    graph.add_edge("verify", END)
    return graph.compile()
