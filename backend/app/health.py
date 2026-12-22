import asyncio
import logging
from time import monotonic

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.engine import make_url

from app.metrics import Metrics, metrics

router = APIRouter(prefix="/health", tags=["health"])
logger = logging.getLogger("themis.health")


class DatabaseProbe:
    def __init__(self, database_url: str, measurements: Metrics = metrics):
        self.dsn = make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)
        self.measurements = measurements
        self.lock = asyncio.Lock()
        self.checked_until = 0.0
        self.available: bool | None = None

    async def check(self) -> bool:
        async with self.lock:
            if monotonic() < self.checked_until:
                return self.available is True
            try:
                with self.measurements.dependency("database", "readiness"):
                    async with asyncio.timeout(2):
                        async with await psycopg.AsyncConnection.connect(self.dsn) as connection:
                            await connection.execute("SELECT 1")
                available = True
            except (psycopg.Error, OSError, TimeoutError):
                available = False
            if self.available != available and (self.available is not None or not available):
                logger.log(logging.INFO if available else logging.WARNING, "Database readiness changed", extra={
                    "fields": {"event": "readiness_changed", "dependency": "database",
                               "ready": available},
                })
            self.available = available
            self.checked_until = monotonic() + 3
            return available


@router.get("/startup")
async def startup() -> dict[str, str]:
    return {"status": "ok", "probe": "startup"}


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok", "probe": "liveness"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    available = await request.app.state.database_probe.check()
    return JSONResponse(
        {"status": "ok" if available else "not_ready", "probe": "readiness",
         "checks": {"database": "ok" if available else "unavailable"}},
        status_code=200 if available else 503,
    )
