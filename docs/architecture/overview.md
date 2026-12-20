# Themis architecture

Themis uses immutable source snapshots to keep repository search, chat
citations, and generated guides reproducible across branch updates.

```mermaid
flowchart LR
    Browser --> Web[Next.js]
    Web --> API[FastAPI]
    GitHub -->|Signed events| API
    API --> PG[(PostgreSQL + pgvector)]
    Import[Import and index worker] -->|Resolve branch and fetch commit| GitHub
    Import --> PG
    Embed[Optional local embedding worker] --> PG
    Guide[LangGraph documentation worker] --> PG
    API -->|Optional public excerpts| Model[OpenAI Responses API]
    Guide -->|Optional public excerpts| Model
```

## Import and index

The API registers a repository in a workspace and queues an import in
PostgreSQL. The worker claims the job, resolves the branch to a commit,
filters the bounded archive, and stores its supported text files in one
transaction. It rebuilds changed chunks and reuses compatible work for
unchanged files. The last searchable snapshot stays active until the new
lexical index is published. Semantic search adds local BGE embeddings when
the optional worker has indexed the snapshot.

## Q&A and guides

Chat threads pin a snapshot. Retrieval loads evidence for each question.
Citation verification checks the quote against its retrieved chunk and
derives the original line numbers. Local answers return excerpts and can
abstain. Hosted generation adds a separate claim review before publishing.

Guides use an audience template with section-specific retrieval. The
document worker saves checkpoints between retrieval, drafting, and
verification. Published guides record the source commit, index generation,
template, and generator. The current guide view checks its cited file
hashes against the latest searchable snapshot. Markdown keeps original
commit links.

## Access and deployment

Workspace ownership is checked when accessing repositories, jobs,
snapshots, chats, guides, and exports. Private imports also require an
administrator-approved GitHub App binding for the workspace and
repository. The import worker receives the App key through a read-only
mount and requests a repository-scoped token. Verified GitHub suspension
and removal events record revocation independently of the workspace
import. Private generation stays local.

Docker Compose runs the API and workers against one PostgreSQL database.
The deployment profile places Caddy in front of the web service and
exposes the readiness and signed-webhook routes. Follow the
[deployment runbook](../runbooks/deploy.md) for HTTPS, upgrades, and
backup checks.
