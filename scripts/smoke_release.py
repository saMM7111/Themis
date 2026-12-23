"""Check the public frontend and the expected live backend release."""

import argparse
import re

import httpx
from prometheus_client.parser import text_string_to_metric_families


def https_origin(value: str) -> str:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as error:
        raise argparse.ArgumentTypeError("enter an HTTPS origin") from error
    if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment or url.path != "/":
        raise argparse.ArgumentTypeError("enter an HTTPS origin without a path or credentials")
    return str(url).rstrip("/")


def check_release(client: httpx.Client, frontend: str, backend: str, commit: str) -> None:
    page = client.get(frontend)
    page.raise_for_status()
    if "Sign in to Themis" not in page.text:
        raise ValueError("Frontend did not return the Themis sign-in page")

    for path, probe in (("ready", "readiness"), ("startup", "startup"), ("live", "liveness")):
        response = client.get(f"{backend}/health/{path}")
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "ok" or payload.get("probe") != probe:
            raise ValueError(f"Backend returned an invalid {probe} response")
        if probe == "readiness" and payload.get("checks", {}).get("database") != "ok":
            raise ValueError("Backend did not report a ready database")

    auth = client.get(f"{backend}/auth/me")
    if auth.status_code != 401 or not auth.headers.get("X-Request-ID"):
        raise ValueError("Unauthenticated request did not return 401 with a request ID")

    response = client.get(f"{backend}/metrics")
    response.raise_for_status()
    samples = (sample for family in text_string_to_metric_families(response.text) for sample in family.samples)
    if not any(sample.name == "application_build_info" and sample.labels.get("commit") == commit
               and sample.value == 1 for sample in samples):
        raise ValueError("Backend metrics do not identify the expected commit")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", required=True, type=https_origin)
    parser.add_argument("--backend", required=True, type=https_origin)
    parser.add_argument("--backend-commit", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.backend_commit):
        parser.error("--backend-commit must be a full lowercase Git commit SHA")
    try:
        with httpx.Client(timeout=90) as client:
            check_release(client, args.frontend, args.backend, args.backend_commit)
    except httpx.HTTPStatusError as error:
        parser.exit(1, f"Smoke check failed for {error.request.url}: HTTP {error.response.status_code}\n")
    except httpx.RequestError as error:
        parser.exit(1, f"Smoke check request failed for {error.request.url}: {type(error).__name__}\n")
    except ValueError as error:
        parser.exit(1, f"Smoke check failed: {error}\n")
    print(f"Themis sign-in, health probes, auth boundary, and backend build {args.backend_commit} verified.")


if __name__ == "__main__":
    main()
