import io
import json
import tarfile

import httpx
import pytest

from app import github_source as source


def archive_bytes(entries):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in entries:
            info = tarfile.TarInfo(name)
            if content is None:
                info.type = tarfile.SYMTYPE
                info.linkname = "../../outside.py"
                archive.addfile(info)
            else:
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
    return data.getvalue()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Pallets/ItsDangerous", "pallets/itsdangerous"),
        ("https://github.com/Pallets/ItsDangerous.git/", "pallets/itsdangerous"),
    ],
)
def test_accepts_public_github_identity(value, expected):
    assert source.repository_slug(value) == expected


@pytest.mark.parametrize(
    "value",
    ["http://github.com/o/r", "https://github.com.evil/o/r", "https://github.com/o/r?ref=x",
     "https://github.com@evil/o/r", "o/..", "o/r/extra"],
)
def test_rejects_urls_and_paths_outside_a_repository_identity(value):
    with pytest.raises(ValueError):
        source.repository_slug(value)


def test_archive_filters_paths_and_keeps_original_line_locations():
    data = archive_bytes([
        ("repo/pkg/main.py", b"def start():\r\n    return 1\r\n"),
        ("repo/../outside.py", b"outside"),
        ("repo/link.py", None),
        ("repo/vendor/dependency.ts", b"anything"),
        ("repo/config/.env.sample.json", b"{}"),
        ("repo/package-lock.json", b"{}"),
        ("repo/pkg/tokens.py", b"TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz1234567890'"),
        ("repo/pkg/opaque.py", b"\xff"),
        ("repo/pkg/model.bin", b"\x00"),
        ("repo/requirements.txt", b"fastapi\n"),
    ])
    result = source.read_archive(io.BytesIO(data))
    assert [file.path for file in result.files] == ["pkg/main.py", "requirements.txt"]
    assert result.files[0].line_count == 2
    assert result.files[0].content == "def start():\r\n    return 1\r\n"
    assert result.skipped_count == 7
    assert result.failed_count == 1


def test_archive_enforces_expansion_limit(monkeypatch):
    monkeypatch.setattr(source, "MAX_EXPANDED", 10_240)
    data = archive_bytes([("repo/bin.dat", b"x" * 30_000), ("repo/readme.md", b"docs")])
    with pytest.raises(source.ImportErrorDetail, match="expanded size limit"):
        source.read_archive(io.BytesIO(data))


def test_archive_rejects_duplicate_eligible_paths():
    data = archive_bytes([("repo/file.py", b"one"), ("repo/file.py", b"two")])
    with pytest.raises(source.ImportErrorDetail, match="duplicate source paths"):
        source.read_archive(io.BytesIO(data))


def test_fetches_only_the_resolved_commit_and_never_follows_redirects():
    commit = "a" * 40
    responses = {
        "https://api.github.com/repos/owner/example": {"default_branch": "team/main"},
        "https://api.github.com/repos/owner/example/git/ref/heads/team/main": {
            "object": {"type": "commit", "sha": commit},
        },
    }

    def github(request):
        url = str(request.url)
        if url in responses:
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps(responses[url]).encode()))
        assert url == f"https://codeload.github.com/owner/example/tar.gz/{commit}"
        return httpx.Response(302, headers={"Location": "https://example.com/"})

    with httpx.Client(transport=httpx.MockTransport(github)) as client:
        assert source.resolve_commit(client, "owner/example", "") == ("team/main", commit)
        with pytest.raises(source.ImportErrorDetail, match="302"):
            source.fetch_archive(client, "owner/example", commit)


@pytest.mark.parametrize("branch", ["", "team/main"])
def test_public_ref_uses_git_when_the_api_is_rate_limited(monkeypatch, branch):
    commit = "a" * 40

    def git_ref(command, **options):
        assert command[-2:] == [
            "https://github.com/owner/example.git", "refs/heads/team/main" if branch else "HEAD",
        ]
        assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"
        output = f"{commit}\trefs/heads/team/main\n" if branch else (
            f"ref: refs/heads/team/main\tHEAD\n{commit}\tHEAD\n"
        )
        return source.subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(source.subprocess, "run", git_ref)
    with httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(403))) as client:
        assert source.resolve_commit(client, "owner/example", branch) == ("team/main", commit)
        with pytest.raises(source.GitHubAccessError):
            source.resolve_commit(client, "owner/example", branch, headers={"Authorization": "fixture"})
