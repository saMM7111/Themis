import logging
from asyncio import CancelledError
from contextlib import contextmanager
from functools import wraps
from time import perf_counter

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from starlette.exceptions import HTTPException

logger = logging.getLogger("themis.metrics")
HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"})
HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)
OPERATION_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 60)


class Metrics:
    def __init__(self, registry: CollectorRegistry = REGISTRY):
        self.registry = registry
        self.build_info = Gauge(
            "application_build_info", "Deployed build identity", ["version", "commit"], registry=registry,
        )
        labels = ["method", "route", "status_code"]
        self.http_requests = Counter(
            "http_server_requests_total", "Completed HTTP requests", labels, registry=registry,
        )
        self.http_duration = Histogram(
            "http_server_request_duration_seconds", "Time to handle an HTTP request", labels,
            buckets=HTTP_BUCKETS, registry=registry,
        )
        self.http_in_flight = Gauge(
            "http_server_requests_in_flight", "HTTP requests currently being handled", registry=registry,
        )
        operation_labels = ["operation", "outcome"]
        self.operation_requests = Counter(
            "application_operations_total", "Completed application operations", operation_labels, registry=registry,
        )
        self.operation_duration = Histogram(
            "application_operation_duration_seconds", "Time for an application operation",
            operation_labels, buckets=OPERATION_BUCKETS, registry=registry,
        )
        self.operation_in_flight = Gauge(
            "application_operations_in_flight", "Application operations in progress", ["operation"], registry=registry,
        )
        dependency_labels = ["dependency", "operation", "outcome"]
        self.dependency_requests = Counter(
            "application_dependency_requests_total", "Dependency operations", dependency_labels,
            registry=registry,
        )
        self.dependency_duration = Histogram(
            "application_dependency_request_duration_seconds", "Time for a dependency operation",
            dependency_labels, buckets=HTTP_BUCKETS, registry=registry,
        )

    def observe_http(self, method: str, route: str, status: int, duration: float) -> None:
        labels = (method if method in HTTP_METHODS else "OTHER", route, str(status))
        with instrument():
            self.http_requests.labels(*labels).inc()
            self.http_duration.labels(*labels).observe(duration)

    @contextmanager
    def dependency(self, dependency: str, operation: str):
        started = perf_counter()
        outcome = "success"
        try:
            yield
        except TimeoutError:
            outcome = "timeout"
            raise
        except CancelledError:
            outcome = "cancelled"
            raise
        except Exception:
            outcome = "error"
            raise
        finally:
            with instrument():
                self.dependency_requests.labels(dependency, operation, outcome).inc()
                self.dependency_duration.labels(dependency, operation, outcome).observe(perf_counter() - started)

    def scrape(self) -> bytes:
        return generate_latest(self.registry)

    @contextmanager
    def operation(self, operation: str):
        started = perf_counter()
        outcome = "success"
        with instrument():
            self.operation_in_flight.labels(operation).inc()
        try:
            yield
        except HTTPException as error:
            outcome = "rejected" if 400 <= error.status_code < 500 else "error"
            raise
        except TimeoutError:
            outcome = "timeout"
            raise
        except CancelledError:
            outcome = "cancelled"
            raise
        except Exception:
            outcome = "error"
            raise
        finally:
            with instrument():
                self.operation_in_flight.labels(operation).dec()
                self.operation_requests.labels(operation, outcome).inc()
                self.operation_duration.labels(operation, outcome).observe(perf_counter() - started)


@contextmanager
def instrument():
    try:
        yield
    except Exception:
        logger.exception("Could not record application metric", extra={"fields": {"event": "metrics_error"}})


metrics = Metrics()


def measure_operation(name: str):
    """Measure a synchronous handler under a code-defined operation name."""
    def decorate(handler):
        @wraps(handler)
        def measured(*args, **kwargs):
            with metrics.operation(name):
                return handler(*args, **kwargs)
        return measured
    return decorate
