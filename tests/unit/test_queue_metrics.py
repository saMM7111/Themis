import asyncio

import psycopg
from prometheus_client import CollectorRegistry

from app.metrics import Metrics
from app.queue_metrics import QueueMonitor


def test_failed_queue_sample_retains_last_success_without_exposing_details(monkeypatch, caplog):
    async def unavailable(_dsn):
        raise psycopg.OperationalError("connection includes a secret")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", unavailable)
    measurements = Metrics(CollectorRegistry())
    monitor = QueueMonitor("postgresql+psycopg://fixture:unused@db/test", measurements)
    measurements.registry.register(monitor)
    monitor.snapshot = (12.0, {("import", "queued"): (2, 30.0)})
    asyncio.run(monitor.sample())
    asyncio.run(monitor.sample())

    assert measurements.registry.get_sample_value("themis_queue_sample_timestamp_seconds") == 12
    assert measurements.registry.get_sample_value("themis_queue_jobs", {"queue": "import", "state": "queued"}) == 2
    assert sum(record.name == "themis.queues" for record in caplog.records) == 1
    assert "connection includes a secret" not in caplog.text
