import logging
import os
import signal
import subprocess
import sys
import time

from app.config import get_settings
from app.telemetry import configure_logging

logger = logging.getLogger("themis.render")


def main() -> int:
    database_url = os.environ["DATABASE_URL"]
    if database_url.startswith("postgresql://"):
        os.environ["DATABASE_URL"] = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if commit := os.environ.get("RENDER_GIT_COMMIT"):
        os.environ.setdefault("APP_COMMIT", commit)
    configure_logging(get_settings().app_env)
    env = os.environ.copy()
    commands = (
        ("-m", "app.server", "--port", env.get("PORT", "10000")),
        ("-m", "app.import_worker"),
        ("-m", "app.document_worker"),
    )
    children = []
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        # Run migrations before accepting traffic or claiming jobs.
        migration = subprocess.Popen(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env,
        )
        children.append(migration)
        while not stopping and migration.poll() is None:
            time.sleep(0.25)
        if stopping or migration.returncode:
            return migration.returncode or 0

        for command in commands:
            children.append(subprocess.Popen([sys.executable, *command], env=env))
        while not stopping:
            for process in children[1:]:
                if process.poll() is not None:
                    logger.error("Service process stopped", extra={"fields": {
                        "event": "child_stopped", "component": process.args[2], "exitCode": process.returncode,
                    }})
                    return 1
            time.sleep(0.25)
        return 0
    finally:
        for process in children:
            if process.poll() is None:
                process.terminate()
        deadline = time.monotonic() + 10
        for process in children:
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    sys.exit(main())
