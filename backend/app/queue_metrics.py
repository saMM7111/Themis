import asyncio
import logging
from time import time

import psycopg
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy.engine import make_url

from app.metrics import Metrics, metrics
from app.models import RUNNING_IMPORT_STATES

logger = logging.getLogger("themis.queues")
QUEUES = ("import", "guide")
STATES = ("queued", "running", "expired")
INTERVAL_SECONDS = 30
SAMPLE_SQL = """
    WITH pending AS (
        SELECT 'import' AS queue, status, lease_until, created_at
        FROM jobs WHERE status = ANY(%s)
        UNION ALL
        SELECT 'guide' AS queue, status, lease_until, created_at
        FROM documents WHERE status IN ('queued', 'running')
    ), classified AS (
        SELECT queue, created_at, CASE
            WHEN status = 'queued' THEN 'queued'
            WHEN lease_until < now() THEN 'expired'
            ELSE 'running'
        END AS state
        FROM pending
    )
    SELECT queue, state, count(*), GREATEST(0, EXTRACT(EPOCH FROM now() - min(created_at)))
    FROM classified GROUP BY queue, state
"""


class QueueMonitor:
    def __init__(self, database_url: str, measurements: Metrics = metrics):
        self.dsn = make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)
        self.measurements = measurements
        self.snapshot: tuple[float, dict[tuple[str, str], tuple[int, float]]] = (0, {})
        self.sample_failed = False

    async def sample(self) -> None:
        try:
            with self.measurements.dependency("database", "queue_sample"):
                async with asyncio.timeout(2):
                    async with await psycopg.AsyncConnection.connect(self.dsn) as connection:
                        result = await connection.execute(SAMPLE_SQL, (["queued", *RUNNING_IMPORT_STATES],))
                        rows = await result.fetchall()
        except (psycopg.Error, OSError, TimeoutError) as error:
            if not self.sample_failed:
                logger.warning("Queue metrics sample failed", extra={"fields": {
                    "event": "queue_sample_failed", "dependency": "database",
                    "failureType": type(error).__name__,
                }})
            self.sample_failed = True
            return

        self.snapshot = (time(), {(queue, state): (count, float(age)) for queue, state, count, age in rows})
        if self.sample_failed:
            logger.info("Queue metrics sampling recovered", extra={"fields": {"event": "queue_sample_recovered"}})
        self.sample_failed = False

    async def run(self) -> None:
        while True:
            await self.sample()
            await asyncio.sleep(INTERVAL_SECONDS)

    def describe(self):
        return (
            GaugeMetricFamily("themis_queue_jobs", "Jobs by current queue state", labels=["queue", "state"]),
            GaugeMetricFamily("themis_queue_oldest_wait_seconds", "Age of the oldest queued job", labels=["queue"]),
            GaugeMetricFamily("themis_queue_sample_timestamp_seconds", "Unix time of the last successful queue sample"),
        )

    def collect(self):
        timestamp, snapshot = self.snapshot
        jobs, wait, observed = self.describe()
        if timestamp:
            for queue in QUEUES:
                for state in STATES:
                    count, age = snapshot.get((queue, state), (0, 0.0))
                    jobs.add_metric([queue, state], count)
                    if state == "queued":
                        wait.add_metric([queue], age)
        observed.add_metric([], timestamp)
        return jobs, wait, observed
