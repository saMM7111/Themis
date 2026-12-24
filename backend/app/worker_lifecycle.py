import logging
import signal
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from app.db import get_engine

logger = logging.getLogger("themis.worker")


@contextmanager
def worker_shutdown(component: str) -> Iterator[Callable[[], bool]]:
    requested_signal: int | None = None

    def stop(signum, _frame):
        nonlocal requested_signal
        if requested_signal is None:
            requested_signal = signum

    handlers = {signum: signal.signal(signum, stop) for signum in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield lambda: requested_signal is not None
    finally:
        if requested_signal is not None:
            fields = {"component": component, "signal": signal.Signals(requested_signal).name}
            logger.info("Worker stopping", extra={"fields": {**fields, "event": "worker_stopping"}})
        try:
            get_engine().dispose()
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)
        if requested_signal is not None:
            logger.info("Worker stopped", extra={"fields": {**fields, "event": "worker_stopped"}})
