import gzip
import json
import os
import re
import subprocess
import tarfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from tempfile import TemporaryFile
from time import monotonic
from typing import BinaryIO
from urllib.parse import quote

import httpx

MAX_ARCHIVE = 25_000_000
MAX_EXPANDED = 80_000_000
MAX_SOURCE_BYTES = 20_000_000
MAX_FILE_BYTES = 500_000
MAX_FILES = 2_000
MAX_ENTRIES = 30_000

REPOSITORY = re.compile(r"([a-z0-9][a-z0-9-]{0,38})/([a-z0-9_.-]{1,100})", re.I | re.ASCII)
SHA = re.compile(r"[a-f0-9]{40}")
EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "vendor", "vendored", "third_party",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".next", "dist", "build", "coverage",
    ".aws", ".ssh", "secrets", "credentials",
}
EXCLUDED_NAMES = {
    ".gitmodules", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock",
    "uv.lock", "poetry.lock", "pipfile.lock", "id_rsa", "id_ed25519",
    "credentials.json", "secrets.json", ".npmrc", ".pypirc",
}
LANGUAGES = {
    ".py": "Python", ".pyi": "Python", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".md": "Markdown", ".mdx": "Markdown", ".rst": "reStructuredText",
    ".yaml": "YAML", ".yml": "YAML", ".json": "JSON", ".toml": "TOML",
    ".ini": "INI", ".cfg": "INI",
}
MANIFESTS = {"dockerfile", "makefile", "pipfile", "requirements.txt", "requirements.in"}
SECRET_CONTENT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{30,}\b|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
)


class ImportErrorDetail(Exception):
    """An import failure that can be displayed to the repository owner."""


class GitHubAccessError(ImportErrorDetail):
    """GitHub denied or rate-limited an HTTP request."""


@dataclass(frozen=True)
class ImportedFile:
    path: str
    language: str
    sha256: str
    line_count: int
    size_bytes: int
    content: str


@dataclass
class ArchiveContents:
    files: list[ImportedFile]
    skipped_count: int = 0
    failed_count: int = 0
    size_bytes: int = 0


def repository_slug(value: str) -> str:
    slug = value.strip()
    if slug.lower().startswith("https://github.com/"):
        slug = slug[len("https://github.com/"):].removesuffix("/").removesuffix(".git")
    match = REPOSITORY.fullmatch(slug)
    if not match or match[2] in {".", ".."}:
        raise ValueError("Enter a GitHub repository as owner/repo or an HTTPS GitHub URL")
    return slug.lower()


def branch_name(value: str) -> str:
    branch = value.strip()
    if branch and (
        len(branch.encode()) > 255
        or re.search(r"[\x00-\x20\x7f~^:?*\[\\]", branch)
        or ".." in branch
        or "@{" in branch
        or branch.endswith(".")
        or any(not part or part.startswith(".") or part.endswith(".lock") for part in branch.split("/"))
    ):
        raise ValueError("Enter a valid Git branch name")
    return branch


def download(
    client: httpx.Client, url: str, destination: BinaryIO, limit: int,
    *, headers: dict[str, str] | None = None,
) -> None:
    deadline = monotonic() + 60
    try:
        with client.stream(
            "GET", url, headers={"Accept-Encoding": "identity", **(headers or {})},
            follow_redirects=False,
        ) as response:
            if response.status_code == 404:
                raise ImportErrorDetail("GitHub repository, branch, or commit not found")
            if response.status_code in {403, 429}:
                raise GitHubAccessError("GitHub denied or rate-limited the request. Retry later.")
            if response.status_code != 200:
                raise ImportErrorDetail(f"GitHub returned HTTP {response.status_code}")
            size = 0
            for chunk in response.iter_raw():
                size += len(chunk)
                if size > limit:
                    raise ImportErrorDetail("GitHub response exceeds the download limit")
                if monotonic() > deadline:
                    raise ImportErrorDetail("GitHub download timed out")
                destination.write(chunk)
    except httpx.HTTPError:
        raise ImportErrorDetail("Could not read GitHub. Retry the import.") from None
    destination.seek(0)


def github_json(client: httpx.Client, path: str, *, headers: dict[str, str] | None = None) -> dict:
    with TemporaryFile() as response:
        download(client, f"https://api.github.com{path}", response, 1_000_000, headers=headers)
        try:
            data = json.load(response)
        except (ValueError, UnicodeError):
            raise ImportErrorDetail("GitHub returned an invalid repository response") from None
    if not isinstance(data, dict):
        raise ImportErrorDetail("GitHub returned an invalid repository response")
    return data


def resolve_commit(
    client: httpx.Client, slug: str, branch: str, *, headers: dict[str, str] | None = None,
    repository: dict | None = None,
) -> tuple[str, str]:
    try:
        return resolve_api_commit(client, slug, branch, headers=headers, repository=repository)
    except GitHubAccessError:
        if headers is not None or repository is not None:
            raise
        return resolve_public_git_commit(slug, branch)


def resolve_public_git_commit(slug: str, branch: str) -> tuple[str, str]:
    ref = f"refs/heads/{branch_name(branch)}" if branch else "HEAD"
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    try:
        result = subprocess.run(
            ["git", "-c", "credential.helper=", "-c", "http.followRedirects=false",
             "ls-remote", "--exit-code", "--symref", f"https://github.com/{repository_slug(slug)}.git", ref],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", env=env, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ImportErrorDetail("Could not read the public GitHub branch. Retry the import.") from None
    if result.returncode == 2:
        raise ImportErrorDetail("GitHub repository, branch, or commit not found")
    if result.returncode != 0:
        raise ImportErrorDetail("Could not read the public GitHub branch. Retry the import.")
    values = [value for value, _, name in (line.partition("\t") for line in result.stdout.splitlines())
              if name == ref]
    if not branch:
        prefix = "ref: refs/heads/"
        branch = next((value.removeprefix(prefix) for value in values if value.startswith(prefix)), "")
        try:
            if not branch or branch_name(branch) != branch:
                raise ValueError
        except ValueError:
            raise ImportErrorDetail("GitHub returned an invalid default branch") from None
    commit = next((value for value in values if SHA.fullmatch(value)), None)
    if commit is None:
        raise ImportErrorDetail("GitHub did not resolve the branch to a commit")
    return branch, commit


def resolve_api_commit(
    client: httpx.Client, slug: str, branch: str, *, headers: dict[str, str] | None,
    repository: dict | None,
) -> tuple[str, str]:
    if not branch:
        if repository is None:
            repository = github_json(client, f"/repos/{slug}", headers=headers)
        branch = repository.get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise ImportErrorDetail("The repository has no default branch")
        try:
            if branch_name(branch) != branch:
                raise ValueError
        except ValueError:
            raise ImportErrorDetail("GitHub returned an invalid default branch") from None
    ref = github_json(client, f"/repos/{slug}/git/ref/heads/{quote(branch)}", headers=headers).get("object")
    commit = ref.get("sha") if isinstance(ref, dict) and ref.get("type") == "commit" else None
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise ImportErrorDetail("GitHub did not resolve the branch to a commit")
    return branch, commit


class BoundedArchive:
    def __init__(self, source: BinaryIO):
        self.source = source
        self.remaining = MAX_EXPANDED

    def read(self, size: int) -> bytes:
        if size < 0 or size > self.remaining:
            raise ImportErrorDetail("Archive exceeds the expanded size limit")
        data = self.source.read(size)
        self.remaining -= len(data)
        return data


def source_path(name: str) -> tuple[str, str] | None:
    parts = name.split("/")
    if len(parts) < 2 or any(part in {"", ".", ".."} for part in parts):
        return None
    path = "/".join(parts[1:])
    folded = path.casefold()
    if (
        len(path.encode("utf-8", errors="surrogatepass")) > 1024
        or re.search(r"[\x00-\x1f\x7f\\\ud800-\udfff]", path)
        or any(part in EXCLUDED_DIRS for part in folded.split("/")[:-1])
    ):
        return None
    filename = PurePosixPath(folded).name
    if (
        filename in EXCLUDED_NAMES
        or filename.startswith((".env", "credentials.", "secrets."))
        or filename.endswith((".min.js", ".generated.ts", ".gen.ts", "_pb2.py"))
    ):
        return None
    language = LANGUAGES.get(PurePosixPath(folded).suffix)
    if filename in MANIFESTS or (filename.startswith("requirements-") and filename.endswith(".txt")):
        language = "Manifest"
    return (path, language) if language else None


def read_archive(source: BinaryIO) -> ArchiveContents:
    result = ArchiveContents([])
    seen_paths: set[str] = set()
    try:
        with gzip.GzipFile(fileobj=source) as inflated:
            with tarfile.open(fileobj=BoundedArchive(inflated), mode="r|", stream=True) as archive:
                for entry_index, member in enumerate(archive, start=1):
                    if entry_index > MAX_ENTRIES:
                        raise ImportErrorDetail("Archive contains too many entries")
                    if member.isdir():
                        continue
                    match = source_path(member.name) if member.isfile() and member.sparse is None else None
                    if match is None or not 0 <= member.size <= MAX_FILE_BYTES:
                        result.skipped_count += 1
                        continue
                    path, language = match
                    if path in seen_paths:
                        raise ImportErrorDetail("Archive contains duplicate source paths")
                    seen_paths.add(path)
                    if len(result.files) >= MAX_FILES or result.size_bytes + member.size > MAX_SOURCE_BYTES:
                        result.skipped_count += 1
                        continue
                    with archive.extractfile(member) as file:
                        raw = file.read(MAX_FILE_BYTES + 1)
                    try:
                        content = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        result.failed_count += 1
                        continue
                    if "\x00" in content or SECRET_CONTENT.search(content):
                        result.skipped_count += 1
                        continue
                    result.files.append(ImportedFile(
                        path, language, sha256(raw).hexdigest(),
                        raw.count(b"\n") + int(bool(raw) and not raw.endswith(b"\n")),
                        len(raw), content,
                    ))
                    result.size_bytes += len(raw)
    except (tarfile.TarError, EOFError, OSError, ValueError):
        raise ImportErrorDetail("GitHub returned a damaged source archive") from None
    if not result.files:
        raise ImportErrorDetail("No eligible source files found in this commit")
    return result


def fetch_archive(client: httpx.Client, slug: str, commit: str) -> ArchiveContents:
    with TemporaryFile() as archive:
        download(client, f"https://codeload.github.com/{slug}/tar.gz/{commit}", archive, MAX_ARCHIVE)
        return read_archive(archive)
