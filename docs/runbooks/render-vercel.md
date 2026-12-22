# Deploy Themis on Render and Vercel

## Render backend

Connect only `saMM7111/Themis` in Render's GitHub integration. Create a
[Render Blueprint](https://dashboard.render.com/blueprints) from `main` using
[render.yaml](../../render.yaml). The Blueprint provisions one Free Docker web
service and one Free PostgreSQL database. It generates an authentication secret,
keeps database traffic on Render's private network, and applies migrations before
the API starts. Import, indexing, and documentation workers run in the same service.
Check that the service's `/health/ready` endpoint returns HTTP 200.

This profile uses keyword search and source excerpts by default. The Free web
service sleeps after 15 minutes without inbound traffic and can take about one
minute to wake. Interrupted jobs resume after their leases expire. Free Render
Postgres expires after 30 days, including the saved source, conversations, and
guides. Use this configuration for a temporary demo.
[Render Free limits](https://render.com/docs/free)

## Backend diagnostics

| Probe | Expected behavior |
| --- | --- |
| `/health/startup` | Returns 200 after the API initializes. The launcher applies migrations before opening the port. |
| `/health/live` | Returns 200 when the API can respond. It makes no remote calls. |
| `/health/ready` | Returns 200 when PostgreSQL responds and 503 when unavailable. The probe allows two seconds and shares its result for three seconds. |

In the Render service logs, filter JSON entries by `event`. For a failing
API request, capture the `X-Request-ID` response header and search for the
matching `requestId`. HTTP entries contain the route template, status, and
duration in milliseconds. Authenticated user and workspace IDs appear when
known. Successful probes are omitted. Changes in database readiness use
`event=readiness_changed`.

`APP_ENV` labels backend logs. It accepts `development`, `test`, or
`production`, defaults to `development` in local Compose, and is set to
`production` by the Render blueprint and Linux HTTPS profile. It is
non-sensitive and changes take effect after a restart. The API requires
`DATABASE_URL` with the SQLAlchemy psycopg driver. The Render launcher
normalizes the platform-provided PostgreSQL URL before starting the API.

The free-tier demo currently uses platform log retention. Prometheus metrics,
alert routing, and application-wide trace propagation are still release work.
The app maintains its existing Alembic migrations and pinned Python requirements
while the migration and dependency workflows are reviewed against the engineering
standards.

## Vercel frontend

Import the same repository on a personal [Vercel Hobby](https://vercel.com/docs/plans/hobby)
account. In GitHub, allow the Vercel integration to access only Themis.
Set the framework to **Next.js**, the root directory to `apps/web`, and the
production branch to `main`. Keep Fluid compute enabled and set these
production environment variables:

| Variable | Value |
| --- | --- |
| `API_BASE_URL` | The actual Render HTTPS service URL |
| `API_TIMEOUT_MS` | `90000` |

Deploy and open the generated `vercel.app` address. The browser session cookie
uses HTTPS. Custom domains are optional. Pushes to `main` deploy automatically
when both Git connections are configured.

For the first account, briefly set `THEMIS_OPEN_REGISTRATION=true` on the Render
service and deploy the change. Open the Vercel site and use **Create account**
with a new email and password. Set registration back to `false` and redeploy.
Sign in and verify a public repository import, a question with source citations,
and a generated guide.

## GitHub App for private imports

Register a separate, account-only [GitHub App](https://github.com/settings/apps/new)
with **Contents** read access and an active webhook at the Render service URL
followed by `/webhooks/github`. Subscribe to **Push** events and set a unique
webhook secret of at least 32 bytes. Install the app only on the selected
repositories. The Render and Vercel GitHub integrations handle builds and
deploys. The Themis GitHub App handles repository imports.
[GitHub App installation](https://docs.github.com/en/apps/using-github-apps/installing-your-own-github-app)

In Render, add the generated private key as a secret file named `themis-github.pem`.
Set `THEMIS_GITHUB_APP_KEY_FILE=/etc/secrets/themis-github.pem`,
`THEMIS_GITHUB_APP_ISSUER` to the App ID, and `THEMIS_GITHUB_WEBHOOK_SECRET`
to the matching webhook secret. Set `THEMIS_GITHUB_BINDINGS` using the
[README binding format](../../README.md#import-a-private-repository), with the
Themis workspace UUID, installation ID, and numeric GitHub repository ID.
The signed-in `GET /workspaces` API response gives the owner their workspace UUID.
Redeploy Render, import the selected private repository, and confirm a push
triggers a refresh.
