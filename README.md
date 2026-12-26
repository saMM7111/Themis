# Themis

Themis is an AI-powered code analysis and documentation platform. Its Next.js
workspace imports GitHub repositories at a specific commit and lets
workspace owners browse the imported source.

See the [architecture overview](docs/architecture/overview.md) for snapshot,
retrieval, and access boundaries.

## Start locally

Install Docker Desktop or Docker Engine with Compose. From the repository root,
create a local `.env` with Python 3.13.

```sh
python -c "import secrets; from pathlib import Path; Path('.env').open('x', encoding='ascii').write(f'POSTGRES_PASSWORD={secrets.token_hex(24)}\nAUTH_SECRET={secrets.token_hex(32)}\n')"
docker compose up -d --build --wait
```

Run the first command on first setup. See [`.env.example`](.env.example) for
optional settings. Keep the database password
URL-safe because Compose passes it in the connection URL. Open
[the workspace](http://localhost:3000), create an account, and sign in.
[API docs](http://localhost:8000/docs) and
[readiness](http://localhost:8000/health/ready) use port 8000 by default.

Compose waits for PostgreSQL, applies Alembic migrations, then starts the API,
import and documentation workers, and frontend. PostgreSQL persists in a named volume. Run `docker compose down`
to stop the stack while retaining data. The included configuration binds ports
to loopback and uses HTTP locally. Set `COOKIE_SECURE=true` if you run the
frontend behind HTTPS.

## Import a repository

Open your personal workspace and enter a GitHub `owner/repo` or its HTTPS
URL. Leave the branch blank to use the repository's default. The worker
resolves the branch to a commit before downloading source. The workspace shows
progress, file counts, and a source browser pinned to the completed snapshot.
Use **Refresh import** to resolve the branch again or retry a failed import.

When a new commit is imported, the previous searchable snapshot stays active
until the replacement index is ready. The indexer reuses chunks for files
whose path, language, and content hash match a compatible previous snapshot.
The embedding worker reuses vectors within the same repository and model
profile when the actual token sequence matches. The first refresh may
recompute vectors created before token fingerprints were recorded.

To refresh automatically, configure a [GitHub push webhook](https://docs.github.com/en/webhooks/using-webhooks/creating-webhooks) with JSON payloads
at `/webhooks/github` on your deployed API. Set `THEMIS_GITHUB_WEBHOOK_SECRET`
to the same random secret in Themis and GitHub. The service validates signed
deliveries, accepts pushes to watched public branches, and queues at most one
follow-up import per repository while another import runs.

### Import a private repository

An administrator must bind each private repository to an existing Themis
workspace. Give the GitHub App **Contents read** access and install it on
the selected repository. Configure its webhook for push and installation
changes using `THEMIS_GITHUB_WEBHOOK_SECRET`. Use workspace IDs from the
authenticated `GET /workspaces` endpoint and record the installation ID and
the GitHub repository's numeric ID. [GitHub App setup](https://docs.github.com/en/apps/creating-github-apps/setting-up-a-github-app/creating-a-github-app)

Set these in the local ignored `.env` file, replacing the sample identifiers:

```dotenv
THEMIS_GITHUB_BINDINGS=[{"workspace_id":"00000000-0000-4000-8000-000000000001","repository":"owner/private-repo","installation_id":123,"repository_id":456}]
THEMIS_GITHUB_APP_ISSUER=your-app-client-id
THEMIS_GITHUB_APP_KEY_FILE_HOST=./.secrets/github-app.pem
```

Store the App key outside Git. The read-only mount must be readable by the
worker's UID 10001. Start the private importer with
`docker compose -f compose.yaml -f compose.github-app.yaml up -d --build --wait`.
Add `-f compose.embedding.yaml` if using the local embedding service.

Themis uses a short-lived token restricted to the bound repository. Private
Q&A and guides use local source excerpts. An installation removal,
suspension, or repository-access removal blocks the affected source,
search, conversations, and guides. Removing a workspace binding also
blocks access. The revocation survives removing and re-registering an
import. To use a replacement installation, update the workspace binding,
remove the blocked import, and register it again.

The worker uses the PostgreSQL job table as its durable queue. Snapshot
publication and job completion share a transaction, so a failed refresh
leaves the previous published snapshot available. Imports use GitHub's
anonymous public endpoints and share their request limits.

Imports allow up to 2,000 UTF-8 source and documentation files, 500 KB per
file, and 20 MB of accepted source. The compressed and expanded archive
limits are 25 MB and 80 MB. The worker skips links, common generated and
vendor paths, binaries, and recognizable credential files. It reads
archive members as data without extracting them onto disk or running code.

The worker builds a lexical code index for each completed snapshot. Use
**Browse source** and **Search source** to find a symbol or source excerpt
and open its exact line range. The index uses Tree-sitter for Python and
TypeScript definitions, Markdown headings for documentation, and bounded
line chunks for other files or parse failures.

### Enable local semantic search

The default stack runs lexical search. To add semantic matches, download the
pinned [BGE small model](https://huggingface.co/BAAI/bge-small-en-v1.5/tree/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a)
and start the Compose embedding service. The service verifies both files
against pinned checksums and computes embeddings locally.

```powershell
$modelDir = '.models/bge-small-en-v1.5'
$modelRevision = 'https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a'
New-Item -ItemType Directory -Path $modelDir -Force | Out-Null
Invoke-WebRequest "$modelRevision/tokenizer.json" -OutFile "$modelDir/tokenizer.json"
Invoke-WebRequest "$modelRevision/onnx/model.onnx" -OutFile "$modelDir/model.onnx"
docker compose -f compose.yaml -f compose.embedding.yaml up -d --build --wait
```

Search combines lexical and vector ranks once the embedding worker publishes
the snapshot's vectors. It continues using the lexical index while vectors
are being built. The `/search` API reports which mode it used and accepts an
explicit lexical mode for evaluation.

## Ask about a snapshot

Open **Browse source**, then **Ask about this snapshot**. A conversation stays
pinned to that commit across refreshes. Each answer either links to lines
in the indexed source or reports that the source does not establish an answer.

The default uses verbatim source excerpts without an external model. To
enable explanations, set `THEMIS_OPENAI_API_KEY` in the local, ignored
`.env` file and rebuild the stack. Set `THEMIS_OPENAI_MODEL` to override
`gpt-4.1-mini` with a model that supports structured outputs. This option
sends the question and selected public source excerpts to OpenAI. Themis
verifies quoted text against the snapshot and reviews claims against their
quotes before displaying them.

## Generate documentation

Open **Generate documentation** from a completed snapshot and choose Developer,
Product manager, or Tech lead. The documentation worker retrieves evidence for
each section, writes the guide, and checks citations before publishing it.
Completed guides show the indexed commit and offer a Markdown download that
records the index generation, template version, and source links.
A repository's guide history keeps earlier versions available. The guide view
flags sections whose cited files changed or disappeared in the active
snapshot. Historic citations and exports still point to the original commit.

**Remove from Themis** deletes that repository's imported source, indexes,
conversations, and guides from the workspace.

Without a hosted model, guides contain audience-specific source excerpts and
mark sections with insufficient evidence. With a model enabled, Themis sends
selected source excerpts to the configured provider and checks the drafted
claims. The database saves workflow progress so a restarted worker can resume
from the last completed stage.

## Run checks

The GitHub Actions workflow runs the unit and frontend checks plus a
disposable PostgreSQL integration suite and Chromium browser journey on
pushes to `main` and on pull requests.

See [Render and Vercel deployment](docs/runbooks/render-vercel.md) for the
free-tier demo, or the [Linux deployment and recovery runbook](docs/runbooks/deploy.md)
for the HTTPS Compose profile, upgrades, and backup verification.
The [public demo validation report](docs/release-validation.md) records the
release checks, benchmark results, and remaining acceptance criteria.

Use Python 3.13 and uv. The backend's `pyproject.toml` and `uv.lock` are the
dependency sources. Run the checks from the repository root.

```sh
uv run --project backend --locked python -m pytest
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

After changing backend dependencies, refresh and commit the lockfile and both
hashed exports. Run these commands from `backend`.

```sh
uv lock
uv export --locked --no-dev --no-annotate --no-header --output-file requirements.txt
uv export --locked --no-annotate --no-header --output-file requirements-test.txt
```

Set `THEMIS_TEST_GITHUB=1` alongside `THEMIS_TEST_API_URL` to exercise a public
GitHub import in the disposable stack. The worker needs outbound HTTPS to
`api.github.com` and `codeload.github.com` for this check.

### Measure retrieval and citations

Use `python -m evals.run --help` for the benchmark runner. Give it a JSON
question set, a repository ID, a snapshot ID, and a repository-owner token
via `THEMIS_EVAL_TOKEN`. The JSON report includes Recall@k, mean reciprocal
rank, p95 retrieval latency, and the retrieval mode the API actually used.
Add `--qa` to measure citation coverage, unanswerable-question abstention,
and p95 answer latency. The runner reads each cited file from the requested
snapshot and fails if a quote, line range, or commit fails verification.
That option creates one conversation per test question and uses the app's
normal answer settings. `--mode` selects how the search benchmark retrieves
evidence.

The PostgreSQL checks run 11 development cases and a separate 30-case
[held-out suite](evals/heldout/README.md). The held-out repositories cover
Python, TypeScript, Markdown, and YAML. GitHub Actions prints retrieval
recall, citation recall, abstention, verified quote counts, and p95 latency.
Human review of claim support and the larger release evaluation are pending.

The deterministic refresh checks in `tests/integration/test_refresh.py`
require `THEMIS_TEST_DATABASE_URL` for a dedicated, migrated PostgreSQL test
database with background workers stopped. Set `THEMIS_TEST_INTERNAL_API_URL`
to the API for that database to exercise guide history and cleanup over HTTP.
Webhook tests also need the same test secret in `THEMIS_TEST_WEBHOOK_SECRET`
and the API's `THEMIS_GITHUB_WEBHOOK_SECRET`.

Integration tests register accounts, so point `THEMIS_TEST_API_URL` at a disposable
stack. For example, in PowerShell with `.env` already configured, use a separate
Compose project and unused local ports.

```powershell
$env:API_PORT = '18000'
$env:WEB_PORT = '13000'
docker compose -p themis-test up -d --build --wait
$env:THEMIS_TEST_API_URL = 'http://127.0.0.1:18000'
python -m pytest
docker compose -p themis-test down --volumes
Remove-Item Env:API_PORT, Env:WEB_PORT, Env:THEMIS_TEST_API_URL
```

With the disposable stack still running, use `npm ci` and
`npx playwright install chromium` in `apps/web`. Set `THEMIS_E2E_BASE_URL`
to that stack's frontend URL and run `npm run test:e2e`. The browser test
creates a test account and imports the public Themis repository.

## Project layout

- `apps/web` contains the Next.js sign-in and workspace UI.
- `backend/app` contains the FastAPI service and SQLAlchemy models.
- `backend/migrations` contains the pgvector and account schema revisions.
- `evals` contains synthetic source code and questions with expected line ranges.
- `tests` covers fixture integrity, API authentication, and workspace isolation.
