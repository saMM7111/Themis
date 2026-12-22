import asyncio
import json
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from pydantic import ValidationError

from app.config import Settings
from app.health import DatabaseProbe, router
from app.metrics import Metrics
from app.telemetry import AccessLog, JsonFormatter, identify


def test_request_log_uses_route_template_and_verified_identity(caplog):
    app = FastAPI()
    measurements = Metrics(CollectorRegistry())
    app.add_middleware(AccessLog, measurements=measurements)
    app.include_router(router)
    owner = UUID("2b2f14f3-244d-4587-a48b-0a2e493f7c88")

    @app.get("/examples/{name}")
    def example(name: str):
        identify(user_id=owner, workspace_id=owner)
        return {"name": name}

    with TestClient(app) as client, caplog.at_level("INFO", logger="themis.http"):
        response = client.get("/examples/raw-identifier?upload=private-input")
        client.get("/missing/another-private-input")
        assert client.get("/health/live").json() == {"status": "ok", "probe": "liveness"}
        assert client.get("/health/startup").json() == {"status": "ok", "probe": "startup"}
    records = [record for record in caplog.records if record.name == "themis.http"]
    logs = [json.loads(JsonFormatter("test").format(record)) for record in records]
    assert len(logs) == 2
    assert logs[0]["url"] == "/examples/{name}"
    assert logs[0]["requestId"] == response.headers["X-Request-ID"]
    assert logs[0]["responseStatus"] == 200
    assert logs[0]["userId"] == logs[0]["tenantId"] == str(owner)
    assert logs[1]["url"] == "unmatched" and "userId" not in logs[1]
    assert "private-input" not in json.dumps(logs)
    labels = {"method": "GET", "route": "/examples/{name}", "status_code": "200"}
    assert measurements.registry.get_sample_value("http_server_requests_total", labels) == 1
    assert measurements.registry.get_sample_value("http_server_request_duration_seconds_count", labels) == 1
    assert measurements.registry.get_sample_value("http_server_requests_in_flight") == 0
    scrape = measurements.scrape()
    assert b"/health/" not in scrape and b"raw-identifier" not in scrape


def test_exception_response_and_log_exclude_exception_message(caplog):
    app = FastAPI()
    app.add_middleware(AccessLog)

    @app.get("/broken")
    async def broken():
        raise RuntimeError("private credentials")

    response = TestClient(app).get("/broken")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    record = next(record for record in caplog.records if record.name == "themis.http")
    data = JsonFormatter("test").format(record)
    assert json.loads(data)["exception"]["type"] == "RuntimeError"
    assert "private credentials" not in data


def test_failed_readiness_is_cached_and_logs_only_one_transition(monkeypatch, caplog):
    async def unavailable(_dsn):
        raise psycopg.OperationalError("private connection details")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", unavailable)
    app = FastAPI()
    app.add_middleware(AccessLog)
    app.include_router(router)
    measurements = Metrics(CollectorRegistry())
    app.state.database_probe = DatabaseProbe("postgresql+psycopg://user:secret@db/test", measurements)
    with TestClient(app) as client:
        for _ in range(2):
            response = client.get("/health/ready")
            assert response.status_code == 503
            assert response.json() == {
                "status": "not_ready", "probe": "readiness", "checks": {"database": "unavailable"},
            }
    readiness = [record for record in caplog.records if record.name == "themis.health"]
    assert len(readiness) == 1
    assert readiness[0].fields["ready"] is False
    assert not [record for record in caplog.records if record.name == "themis.http"]
    labels = {"dependency": "database", "operation": "readiness", "outcome": "error"}
    assert measurements.registry.get_sample_value("application_dependency_requests_total", labels) == 1


def test_database_probe_timeout(monkeypatch):
    async def blocked(_dsn):
        await asyncio.sleep(30)

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", blocked)
    probe = DatabaseProbe("postgresql+psycopg://user:secret@db/test")
    assert asyncio.run(probe.check()) is False


def test_operation_metrics_capture_rejections_and_release_in_flight_count():
    measurements = Metrics(CollectorRegistry())
    with pytest.raises(HTTPException), measurements.operation("queue_guide"):
        assert measurements.registry.get_sample_value(
            "application_operations_in_flight", {"operation": "queue_guide"},
        ) == 1
        raise HTTPException(409, detail="private input")
    assert measurements.registry.get_sample_value(
        "application_operations_in_flight", {"operation": "queue_guide"},
    ) == 0
    assert measurements.registry.get_sample_value(
        "application_operations_total", {"operation": "queue_guide", "outcome": "rejected"},
    ) == 1


def test_invalid_database_url_does_not_disclose_credentials(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "unsupported://user:sensitive-value@db/test")
    monkeypatch.setenv("AUTH_SECRET", "a" * 32)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "DATABASE_URL" in str(error.value)
    assert "sensitive-value" not in str(error.value)
