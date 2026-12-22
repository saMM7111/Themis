import argparse

import uvicorn

from app.config import get_settings
from app.telemetry import configure_logging


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    configure_logging(get_settings().app_env)
    uvicorn.run(
        "app.main:app", host="0.0.0.0", port=args.port,
        access_log=False, log_config=None, timeout_graceful_shutdown=8,
    )


if __name__ == "__main__":
    main()
