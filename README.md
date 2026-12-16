# Themis

Themis is an AI-powered code analysis and documentation platform. Phase 1
provides a local Next.js workspace, a FastAPI service, PostgreSQL with pgvector,
and account registration with one personal workspace per user.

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

Compose waits for PostgreSQL, applies Alembic migrations, then starts the API
and frontend. PostgreSQL persists in a named volume. Run `docker compose down`
to stop the stack while retaining data. The included configuration binds ports
to loopback and uses HTTP locally. Set `COOKIE_SECURE=true` if you run the
frontend behind HTTPS.

## Run checks

Activate a Python 3.13 virtual environment, then run the checks from the repository root.

```sh
python -m pip install -r backend/requirements-test.txt
python -m pytest
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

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

## Project layout

- `apps/web` contains the Next.js sign-in and workspace UI.
- `backend/app` contains the FastAPI service and SQLAlchemy models.
- `backend/migrations` contains the pgvector and account schema revisions.
- `evals` contains synthetic source code and questions with expected line ranges.
- `tests` covers fixture integrity, API authentication, and workspace isolation.
