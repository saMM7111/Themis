import json
import logging
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone
from time import perf_counter
from uuid import UUID, uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.metrics import Metrics, instrument, metrics

PROBES = frozenset({"/health", "/health/startup", "/health/ready", "/health/live", "/metrics"})
identity: ContextVar[dict[str, str] | None] = ContextVar("request_identity", default=None)
http_log = logging.getLogger("themis.http")


def identify(*, user_id: UUID | None = None, workspace_id: UUID | None = None) -> None:
    fields = identity.get()
    if fields is not None:
        if user_id is not None:
            fields["userId"] = str(user_id)
        if workspace_id is not None:
            fields["tenantId"] = str(workspace_id)


class JsonFormatter(logging.Formatter):
    def __init__(self, env: str):
        super().__init__()
        self.env = env

    def format(self, record: logging.LogRecord) -> str:
        fields = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "themis",
            "env": self.env,
            "loggerName": record.name,
            "event": "log",
            "message": record.getMessage(),
            **(identity.get() or {}),
            **getattr(record, "fields", {}),
        }
        if record.exc_info and record.exc_info[0] is not None:
            exception_type, _, stack = record.exc_info
            fields["exception"] = {
                "type": exception_type.__name__,
                "frames": [
                    f"{frame.filename}:{frame.lineno} {frame.name}"
                    for frame in traceback.extract_tb(stack)
                ],
            }
        return json.dumps(fields)


def configure_logging(env: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(env))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("httpx", "urllib3", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)


class AccessLog:
    def __init__(self, app: ASGIApp, measurements: Metrics = metrics):
        self.app = app
        self.measurements = measurements

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        token = identity.set({"requestId": request_id})
        started = perf_counter()
        status = 500
        response_started = False
        business_request = scope["path"] not in PROBES
        if business_request:
            with instrument():
                self.measurements.http_in_flight.inc()

        async def track(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        failure = None
        try:
            await self.app(scope, receive, track)
        except Exception as error:
            failure = error
            if response_started:
                raise
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
            await response(scope, receive, track)
        finally:
            try:
                route = getattr(scope.get("route"), "path", "unmatched")
                duration = perf_counter() - started
                if business_request:
                    with instrument():
                        self.measurements.http_in_flight.dec()
                    self.measurements.observe_http(scope["method"], route, status, duration)
                if business_request or failure is not None or (status >= 500 and status != 503):
                    fields = {
                        **(identity.get() or {}),
                        "event": "http", "method": scope["method"],
                        "url": route,
                        "requestHttpVersion": scope["http_version"],
                        "responseStatus": status, "responseTime": round(duration * 1000, 2),
                    }
                    if failure is not None:
                        fields["failureType"] = type(failure).__name__
                    level = logging.ERROR if status >= 500 or failure is not None else logging.INFO
                    http_log.log(level, "HTTP request", exc_info=failure, extra={"fields": fields})
            finally:
                identity.reset(token)
