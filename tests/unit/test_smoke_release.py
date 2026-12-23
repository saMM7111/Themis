import httpx
import pytest

from scripts.smoke_release import check_release

LIVE_COMMIT = "a" * 40


@pytest.mark.parametrize("expected", [LIVE_COMMIT, "b" * 40])
def test_release_smoke_requires_the_expected_backend_commit(expected):
    def deployment(request):
        if request.url.host == "web.example":
            return httpx.Response(200, text="<h2>Sign in to Themis</h2>")
        path = request.url.path
        if path.startswith("/health/"):
            probe = {"ready": "readiness", "live": "liveness", "startup": "startup"}[path.split("/")[-1]]
            return httpx.Response(200, json={"status": "ok", "probe": probe, "checks": {"database": "ok"}})
        if path == "/auth/me":
            return httpx.Response(401, headers={"X-Request-ID": "fixture"})
        assert path == "/metrics"
        return httpx.Response(200, text=f'application_build_info{{commit="{LIVE_COMMIT}",version="0.1.0"}} 1\n')

    with httpx.Client(transport=httpx.MockTransport(deployment)) as client:
        if expected == LIVE_COMMIT:
            check_release(client, "https://web.example", "https://api.example", expected)
        else:
            with pytest.raises(ValueError, match="expected commit"):
                check_release(client, "https://web.example", "https://api.example", expected)
