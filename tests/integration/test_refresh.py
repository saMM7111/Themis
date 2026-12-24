import asyncio
import json
import os
from datetime import timedelta
from hashlib import sha256
from hmac import digest
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from prometheus_client import CollectorRegistry
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import document_graph, document_worker, embedding_worker, import_worker, index_worker
from app.document_graph import LOCAL_MODEL, TEMPLATE, DocumentSection
from app.documents import document_freshness
from app.evidence import Citation, SupportedClaim
from app.github_source import LANGUAGES
from app.metrics import Metrics
from app.models import (
    CodeChunk, DocumentRun, EmbeddingGeneration, ImportJob, IndexGeneration, PassageEmbedding,
    Repository, Snapshot, SourceFile, User, WebhookEvent, Workspace,
)
from app.repositories import active_snapshot
from app.queue_metrics import QueueMonitor
from evals.run import Case, run_suite


class RecordingModel:
    def __init__(self):
        self.encoded = []

    def passage_tokens(self, path, symbol, content):
        return [list(f"{path}:{symbol}:{content}".encode())]

    def encode_batch(self, sequences):
        self.encoded.extend(sequences)
        return [[1.0, *([0.0] * 383)] for _ in sequences]


@pytest.fixture
def database_engine(monkeypatch):
    url = os.environ.get("THEMIS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set THEMIS_TEST_DATABASE_URL to a dedicated migrated PostgreSQL database")
    engine = create_engine(url, hide_parameters=True)
    monkeypatch.setattr(index_worker, "get_engine", lambda: engine)
    monkeypatch.setattr(embedding_worker, "get_engine", lambda: engine)
    monkeypatch.setattr(import_worker, "get_engine", lambda: engine)
    yield engine
    engine.dispose()


def seed_repository(engine):
    with Session(engine) as db, db.begin():
        user = User(email=f"{uuid4().hex}@example.com", password_hash="fixture")
        db.add(user)
        db.flush()
        workspace = Workspace(owner_id=user.id, name="Fixture workspace")
        db.add(workspace)
        db.flush()
        repository = Repository(workspace_id=workspace.id, slug="fixture/refresh", branch="main")
        db.add(repository)
        db.flush()
        return repository.id


def seed_snapshot(engine, repository_id, commit, files):
    with Session(engine) as db, db.begin():
        snapshot = Snapshot(
            repository_id=repository_id, commit_sha=commit, file_count=len(files), skipped_count=0,
            failed_count=0, size_bytes=sum(len(content) for content in files.values()),
        )
        db.add(snapshot)
        db.flush()
        db.add(ImportJob(
            repository_id=repository_id, snapshot_id=snapshot.id, status="completed",
            commit_sha=commit, attempts=1,
        ))
        db.add_all(SourceFile(
            snapshot_id=snapshot.id, path=path, language=LANGUAGES[Path(path).suffix], content=content,
            line_count=len(content.splitlines()), size_bytes=len(content),
            sha256=sha256(content.encode()).hexdigest(),
        ) for path, content in files.items())
        return snapshot.id


def source_claim(path):
    return SupportedClaim(text="Source excerpt", citation=Citation(
        chunk_id=uuid4(), path=path, start_line=1, end_line=1, commit_sha="a" * 40,
        quote="def example():",
    ))


def test_queue_metrics_report_waiting_and_expired_jobs(database_engine):
    engine = database_engine
    measurements = Metrics(CollectorRegistry())
    monitor = QueueMonitor(engine.url.render_as_string(hide_password=False), measurements)
    measurements.registry.register(monitor)
    repository = seed_repository(engine)
    snapshot = seed_snapshot(engine, repository, "1" * 40, {"api.py": "def api():\n    return 1\n"})
    assert index_worker.index_next()
    with Session(engine) as db, db.begin():
        index = db.scalar(select(IndexGeneration).where(IndexGeneration.snapshot_id == snapshot))
        db.add(ImportJob(
            repository_id=repository, status="queued", created_at=import_worker.now() - timedelta(seconds=12),
        ))
        db.add(DocumentRun(
            snapshot_id=snapshot, index_generation_id=index.id, request_id=uuid4(),
            audience="developer", template_version=TEMPLATE, model=LOCAL_MODEL,
            status="running", attempts=1, lease_until=document_worker.now() - timedelta(seconds=1),
        ))

    asyncio.run(monitor.sample())
    assert measurements.registry.get_sample_value("themis_queue_sample_timestamp_seconds") > 0
    assert measurements.registry.get_sample_value("themis_queue_jobs", {"queue": "import", "state": "queued"}) == 1
    assert measurements.registry.get_sample_value("themis_queue_jobs", {"queue": "guide", "state": "expired"}) == 1
    age = measurements.registry.get_sample_value("themis_queue_oldest_wait_seconds", {"queue": "import"})
    assert age >= 12
    with Session(engine) as db, db.begin():
        db.delete(db.get(Repository, repository))
    asyncio.run(monitor.sample())
    assert measurements.registry.get_sample_value("themis_queue_jobs", {"queue": "guide", "state": "expired"}) == 0


def test_document_worker_reclaims_a_saved_checkpoint(database_engine, monkeypatch):
    engine = database_engine
    monkeypatch.setattr(document_graph, "get_engine", lambda: engine)
    monkeypatch.setattr(document_worker, "get_engine", lambda: engine)
    repository = seed_repository(engine)
    snapshot = seed_snapshot(engine, repository, "f" * 40, {
        "api.py": "def publish_api_route():\n    return 'api endpoint'\n",
    })
    assert index_worker.index_next()
    with Session(engine) as db, db.begin():
        generation = db.scalar(select(IndexGeneration).where(IndexGeneration.snapshot_id == snapshot))
        run = DocumentRun(
            snapshot_id=snapshot, index_generation_id=generation.id, request_id=uuid4(),
            audience="developer", template_version=TEMPLATE, model=LOCAL_MODEL,
        )
        db.add(run)
        db.flush()
        run_id = run.id

    class ProcessStopped(BaseException):
        pass

    class InterruptedGraph:
        def stream(self, state, **_options):
            yield {"retrieve": document_graph.retrieve(state)}
            raise ProcessStopped

    first = document_worker.claim()
    assert first[:2] == (run_id, 1)
    with pytest.raises(ProcessStopped):
        document_worker.process(InterruptedGraph(), *first)
    assert document_worker.claim() is None

    with Session(engine) as db, db.begin():
        saved = db.get(DocumentRun, run_id)
        assert saved.stage == "write"
        assert any(saved.checkpoint["evidence"])
        saved.lease_until = document_worker.now() - timedelta(seconds=1)

    def unexpected_retrieval(_state):
        pytest.fail("An interrupted guide should use the saved evidence")

    monkeypatch.setattr(document_graph, "retrieve", unexpected_retrieval)
    recovered = document_worker.claim()
    assert recovered[:2] == (run_id, 2)
    assert recovered[2]["next_step"] == "write"
    assert not document_worker.update_claim(run_id, 1, status="completed")
    document_worker.process(document_graph.build_graph(), *recovered)

    with Session(engine) as db, db.begin():
        finished = db.get(DocumentRun, run_id)
        assert (finished.status, finished.stage) == ("completed", "complete")
        assert finished.checkpoint is None and finished.lease_until is None
        claims = [claim for section in finished.sections for claim in section["claims"]]
        assert claims and all(claim["citation"]["commit_sha"] == "f" * 40 for claim in claims)
        db.delete(db.get(Repository, repository))


def test_reuses_only_compatible_sources_and_keeps_last_searchable_snapshot(database_engine, monkeypatch):
    engine = database_engine
    repository = seed_repository(engine)
    original_source = {
        "core.py": "def stable():\n    return True\n",
        "rules.py": "def threshold():\n    return 7\n",
        "legacy.py": "def retired():\n    return None\n",
    }
    first = seed_snapshot(engine, repository, "a" * 40, original_source)
    assert index_worker.index_next()
    model = RecordingModel()
    assert embedding_worker.embed_next(model)
    assert len(model.encoded) == 3

    parsed = []
    original_parser = index_worker.source_chunks

    def record_parse(path, *args):
        parsed.append(path)
        return original_parser(path, *args)

    monkeypatch.setattr(index_worker, "source_chunks", record_parse)
    updated_source = {
        "core.py": original_source["core.py"],
        "rules.py": original_source["rules.py"].replace("7", "8"),
        "added.py": "def new_file():\n    return False\n",
    }
    second = seed_snapshot(engine, repository, "b" * 40, updated_source)
    with Session(engine) as db:
        assert active_snapshot(db, repository).id == first

    assert index_worker.index_next()
    assert set(parsed) == {"rules.py", "added.py"}
    assert embedding_worker.embed_next(model)
    assert len(model.encoded) == 5

    with Session(engine) as db:
        assert active_snapshot(db, repository).id == second
        first_index = db.scalar(select(IndexGeneration).where(IndexGeneration.snapshot_id == first))
        generation = db.scalar(select(IndexGeneration).where(IndexGeneration.snapshot_id == second))
        assert generation.reused_file_count == 1
        assert generation.chunk_count == 3
        embedded = db.scalar(select(EmbeddingGeneration).where(
            EmbeddingGeneration.index_generation_id == generation.id
        ))
        assert embedded.reused_passage_count == 1
        records = db.execute(select(CodeChunk.id, CodeChunk.content, SourceFile.path)
            .join(SourceFile).where(CodeChunk.generation_id == generation.id)).all()
        old_ids = set(db.scalars(select(CodeChunk.id).where(CodeChunk.generation_id == first_index.id)))
        assert {row.path for row in records} == updated_source.keys()
        assert all(row.id not in old_ids and row.content == updated_source[row.path].rstrip("\n") for row in records)
        assert document_freshness(db, db.get(Snapshot, second), []).status == "current"
        before = db.get(Snapshot, first)
        stable = DocumentSection(title="Stable source", claims=[source_claim("core.py")], limitation=None)
        assert document_freshness(db, before, [stable]).status == "unchanged"
        moving = DocumentSection(
            title="Changing source", claims=[source_claim("rules.py"), source_claim("legacy.py")],
            limitation=None,
        )
        stale = document_freshness(db, before, [stable, moving])
        assert stale.status == "stale"
        assert stale.changed_paths == ["rules.py"]
        assert stale.missing_paths == ["legacy.py"]
        assert stale.latest_snapshot_id == second

    other_repository = seed_repository(engine)
    seed_snapshot(engine, other_repository, "c" * 40, {"core.py": original_source["core.py"]})
    assert index_worker.index_next()
    assert embedding_worker.embed_next(model)
    assert len(model.encoded) == 6


def test_eval_runner_scores_seeded_http_snapshot(database_engine):
    base = os.environ.get("THEMIS_TEST_INTERNAL_API_URL")
    if not base:
        pytest.skip("Set THEMIS_TEST_INTERNAL_API_URL to the API for the dedicated database")
    engine = database_engine
    evals = Path(__file__).resolve().parents[2] / "evals"
    with httpx.Client(base_url=base, timeout=10) as client:
        signup = client.post("/auth/register", json={
            "email": f"{uuid4().hex}@example.com", "password": uuid4().hex,
        })
        signup.raise_for_status()
        client.headers["Authorization"] = f"Bearer {signup.json()['access_token']}"
        workspace = client.get("/workspaces").json()[0]["id"]
        with Session(engine) as db, db.begin():
            repository = Repository(workspace_id=UUID(workspace), slug="fixture/support-queue", branch="main")
            db.add(repository)
            db.flush()
            repository_id = repository.id
        source = evals / "fixtures" / "support_queue" / "queue_rules.py"
        snapshot_id = seed_snapshot(engine, repository_id, "d" * 40, {
            source.name: source.read_text(encoding="utf-8"),
        })
        assert index_worker.index_next()
        assert embedding_worker.embed_next(RecordingModel())
        raw = json.loads((evals / "questions" / "support_queue.json").read_text(encoding="utf-8"))
        cases = [Case.model_validate(case) for case in raw]
        report = run_suite(client, cases, str(repository_id), str(snapshot_id), "lexical", 10, True)

        with Session(engine) as db, db.begin():
            generation = db.scalar(select(IndexGeneration).where(IndexGeneration.snapshot_id == snapshot_id))
            chunk = db.scalar(select(CodeChunk).where(
                CodeChunk.generation_id == generation.id, CodeChunk.symbol == "can_auto_close",
            ).limit(1))
            section = DocumentSection(title="Auto-close rule", limitation=None, claims=[
                SupportedClaim(text="Auto-close rule", citation=Citation(
                    chunk_id=chunk.id, path=source.name, start_line=chunk.start_line,
                    end_line=chunk.end_line, commit_sha="d" * 40, quote=chunk.content,
                )),
            ])
            guide = DocumentRun(
                snapshot_id=snapshot_id, index_generation_id=generation.id, request_id=uuid4(),
                audience="developer", template_version="fixture", model="source-excerpts", status="completed",
                stage="complete", sections=[section.model_dump(mode="json")], completed_at=import_worker.now(),
            )
            db.add(guide)
            db.flush()
            guide_id = guide.id

        replacement = seed_snapshot(engine, repository_id, "e" * 40, {
            source.name: source.read_text(encoding="utf-8").replace(">= 7", ">= 8"),
        })
        assert index_worker.index_next()
        assert embedding_worker.embed_next(RecordingModel())
        history = client.get(f"/repositories/{repository_id}/documents", params={"include_history": True}).json()
        assert history[0]["id"] == str(guide_id)
        assert history[0]["snapshot_id"] == str(snapshot_id)
        detail = client.get(f"/documents/{guide_id}").json()
        assert detail["freshness"]["status"] == "stale"
        assert detail["freshness"]["latest_snapshot_id"] == str(replacement)
        assert detail["freshness"]["changed_paths"] == [source.name]
        assert f"/blob/{'d' * 40}/" in client.get(f"/documents/{guide_id}/export").text

        conversations = client.get("/conversations", params={
            "repository_id": str(repository_id), "snapshot_id": str(snapshot_id),
        }).json()
        with httpx.Client(base_url=base, timeout=10) as outsider:
            signed_in = outsider.post("/auth/register", json={
                "email": f"{uuid4().hex}@example.com", "password": uuid4().hex,
            })
            outsider.headers["Authorization"] = f"Bearer {signed_in.json()['access_token']}"
            assert outsider.delete(f"/repositories/{repository_id}").status_code == 404

        with Session(engine) as db:
            generations = list(db.scalars(select(IndexGeneration.id).where(
                IndexGeneration.snapshot_id.in_((snapshot_id, replacement)),
            )))
            vector_indexes = list(db.scalars(select(EmbeddingGeneration.id).where(
                EmbeddingGeneration.index_generation_id.in_(generations),
            )))
        assert client.delete(f"/repositories/{repository_id}").status_code == 204
        assert client.get(f"/documents/{guide_id}/export").status_code == 404
        assert client.get(f"/conversations/{conversations[0]['id']}/messages").status_code == 404
        assert client.get(f"/repositories/{repository_id}/snapshots").status_code == 404
        with Session(engine) as db:
            assert db.scalar(select(PassageEmbedding.chunk_id).where(
                PassageEmbedding.generation_id.in_(vector_indexes),
            ).limit(1)) is None
    print(json.dumps({
        field: report[field] for field in (
            "cases", "recall_at_k", "mean_reciprocal_rank", "citation_recall", "unanswerable_abstention_rate",
        )
    }))
    assert report["commit_sha"] == "d" * 40
    assert report["recall_at_k"] >= 0.5
    assert report["citation_recall"] >= 0.5
    assert report["citations_verified"] >= 2
    assert report["p95_answer_ms"] > 0
    assert report["unanswerable_abstention_rate"] == 1.0


@pytest.mark.parametrize(("suite", "held_out"), [
    ("shipping", False), ("library_kiosk", False),
    ("transit", True), ("gallery", True), ("lending", True),
])
def test_additional_retrieval_suites(database_engine, suite, held_out):
    base = os.environ.get("THEMIS_TEST_INTERNAL_API_URL")
    if not base:
        pytest.skip("Set THEMIS_TEST_INTERNAL_API_URL to the API for the dedicated database")
    evals = Path(__file__).resolve().parents[2] / "evals"
    fixture = evals / "heldout" / suite / "source" if held_out else evals / "fixtures" / suite
    questions = fixture.parent / "questions.json" if held_out else evals / "questions" / f"{suite}.json"
    sources = {file.relative_to(fixture).as_posix(): file.read_text(encoding="utf-8")
               for file in fixture.rglob("*") if file.is_file() and file.suffix.lower() in LANGUAGES}
    raw = json.loads(questions.read_text(encoding="utf-8"))
    cases = [Case.model_validate(case) for case in raw]
    engine = database_engine
    with httpx.Client(base_url=base, timeout=20) as client:
        signup = client.post("/auth/register", json={
            "email": f"{uuid4().hex}@example.com", "password": uuid4().hex,
        })
        signup.raise_for_status()
        client.headers["Authorization"] = f"Bearer {signup.json()['access_token']}"
        workspace = client.get("/workspaces").json()[0]["id"]
        with Session(engine) as db, db.begin():
            repository = Repository(workspace_id=UUID(workspace), slug=f"fixture/{suite}", branch="main")
            db.add(repository)
            db.flush()
            repository_id = repository.id
        fixture_commit = sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()[:40]
        snapshot = seed_snapshot(engine, repository_id, fixture_commit, sources)
        assert index_worker.index_next()
        report = run_suite(client, cases, str(repository_id), str(snapshot), "lexical", 10, True)
        assert client.delete(f"/repositories/{repository_id}").status_code == 204
    print(suite, {field: report[field] for field in (
        "cases", "recall_at_k", "citation_recall", "unanswerable_abstention_rate", "citations_verified",
        "p95_retrieval_ms", "p95_answer_ms",
    )})
    assert report["cases"] == len(cases)
    assert report["recall_at_k"] >= 0.85
    assert report["citations_verified"] > 0
    if held_out:
        assert report["unanswerable_abstention_rate"] >= 0.90


def test_signed_push_queues_one_trailing_import_without_disrupting_inflight_work(database_engine):
    base = os.environ.get("THEMIS_TEST_INTERNAL_API_URL")
    secret = os.environ.get("THEMIS_TEST_WEBHOOK_SECRET")
    if not base or not secret:
        pytest.skip("Configure the disposable API's webhook secret to test deliveries")
    engine = database_engine
    repository = seed_repository(engine)
    with Session(engine) as db, db.begin():
        watched = db.get(Repository, repository)
        watched.slug = f"fixture/webhook-{uuid4().hex}"
        slug = watched.slug
        running = ImportJob(
            repository_id=repository, status="fetching", attempts=1,
            lease_until=import_worker.now() + timedelta(minutes=5),
        )
        db.add(running)
        db.flush()
        running_id = running.id

    payload = {
        "ref": "refs/heads/main", "deleted": False,
        "repository": {"full_name": slug, "default_branch": "main", "private": False},
    }
    body = json.dumps(payload).encode()
    delivery = uuid4()
    headers = {
        "X-GitHub-Event": "push", "X-GitHub-Delivery": str(delivery),
        "X-Hub-Signature-256": "sha256=" + digest(secret.encode(), body, "sha256").hex(),
    }
    with httpx.Client(base_url=base, timeout=10) as client:
        assert client.post("/webhooks/github", content=body + b" ", headers=headers).status_code == 401
        accepted = client.post("/webhooks/github", content=body, headers=headers)
        assert accepted.status_code == 202, accepted.text
        assert accepted.json() == {"queued": 1, "duplicate": False}
        assert client.post("/webhooks/github", content=body, headers=headers).json() == {
            "queued": 0, "duplicate": True,
        }
        assert client.post("/webhooks/github", content=body, headers={
            **headers, "X-GitHub-Delivery": str(uuid4()),
        }).json() == {"queued": 0, "duplicate": False}
    assert import_worker.claim_next() is None
    with Session(engine) as db, db.begin():
        claim = db.get(ImportJob, running_id)
        claim.lease_until = import_worker.now() - timedelta(seconds=1)
        assert db.get(WebhookEvent, delivery) is not None
    recovered = import_worker.claim_next()
    assert recovered.job_id == running_id
    assert recovered.attempt == 2
    assert import_worker.claim_next() is None
    import_worker.fail(recovered, "Fixture interruption")
    trailing = import_worker.claim_next()
    assert trailing.repository_id == repository and trailing.job_id != running_id
    import_worker.fail(trailing, "Fixture finished")
