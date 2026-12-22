import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST
from starlette.responses import Response

from app import auth, conversations, documents, health, repositories, search, webhooks, workspaces
from app.config import get_settings
from app.metrics import instrument, metrics
from app.telemetry import AccessLog

logger = logging.getLogger("themis.api")


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    application.state.database_probe = health.DatabaseProbe(settings.database_url)
    with instrument():
        metrics.build_info.labels(application.version, settings.app_commit).set(1)
    logger.info("Application started", extra={"fields": {"event": "startup_completed"}})
    try:
        yield
    finally:
        logger.info("Application stopped", extra={"fields": {"event": "shutdown_completed"}})


app = FastAPI(title="Themis API", version="0.1.0", lifespan=lifespan)
app.add_middleware(AccessLog)
app.include_router(auth.router)
app.include_router(workspaces.router)
app.include_router(repositories.router)
app.include_router(search.router)
app.include_router(conversations.router)
app.include_router(documents.router)
app.include_router(webhooks.router)
app.include_router(health.router)


@app.get("/metrics", include_in_schema=False)
def scrape_metrics() -> Response:
    return Response(metrics.scrape(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})
