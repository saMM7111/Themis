# Deploy Themis on a Linux host

Use a Linux host running Docker Engine and Docker Compose. Point a DNS name at
the host and make ports 80 and 443 available for Caddy. Check out the release
commit and populate an ignored `.env` with unique values for `POSTGRES_PASSWORD`
and `AUTH_SECRET`. Set `THEMIS_SITE_ADDRESS` to the public hostname without a scheme
or path. Caddy obtains and renews TLS certificates for that hostname.

If the database is new, start the local Compose profile on the deployment
host and create a demo account through its loopback-only frontend, for example
through an SSH tunnel. Stop that profile with `docker compose down` after setup.
The production profile reuses the data volume and closes new account signup
by default. Set `THEMIS_OPEN_REGISTRATION=true` explicitly to allow new signups.

```sh
docker compose -f compose.yaml -f compose.deploy.yaml up -d --build --wait
curl --fail https://themis.example.com/health/ready
```

The gateway serves the web application, health probes, and GitHub webhook.
The frontend uses HTTPS-only session cookies. The database, worker, and internal
API ports stay on the container network. Append the embedding and GitHub App
overrides from the README when those features are configured on the host.

## Update

Back up the data, check out a verified release commit, and rerun the startup
command. The migration container applies the schema before the application
services start. Verify readiness, sign in, and open a previously imported
snapshot and its saved guide before announcing a rollout.

If startup fails, inspect the migration logs before retrying.

```sh
docker compose -f compose.yaml -f compose.deploy.yaml logs migrate
```

## Back up and verify

On the deployment host, write a PostgreSQL custom-format dump to a private
directory. Store a copy according to the workspace's data retention policy.

```sh
umask 077
mkdir -p backups
docker compose -f compose.yaml -f compose.deploy.yaml exec -T db \
  pg_dump -U themis -Fc themis > "backups/themis-$(date -u +%Y%m%d-%H%M%S).dump"
```

To test recovery, restore a copy to a **separate empty database** on an isolated
test stack. Replace the database URL and backup path in the example. The
restored database should show the backed-up Alembic revision and known
snapshot counts before you rely on it for recovery.

```sh
pg_restore --exit-on-error --no-owner --dbname "$THEMIS_TEST_RESTORE_URL" backup.dump
psql "$THEMIS_TEST_RESTORE_URL" -c 'SELECT version_num FROM alembic_version'
psql "$THEMIS_TEST_RESTORE_URL" -c 'SELECT count(*) FROM snapshots'
```

GitHub Actions also checks recovery with data created by the Chromium journey.
It dumps the disposable test database, restores into a separate database, and
compares the schema revision and counts of snapshots, source files, and
completed guides. The temporary dump and restore database are cleaned up.
