# Themis public demo validation

December 26, 2026

The free-tier demo is live on [Vercel](https://themis-bay.vercel.app/) with its API on [Render](https://themis-api-d91o.onrender.com/health/ready). The December 26 HTTPS smoke check verified sign-in page delivery, health probes, unauthenticated API access controls, and Render build `fd59b7d5f022a02209d036dd23da9d2840fc10f6`. Registration is closed for the demo. The public flow passed in the signed-in live workspace earlier in the release window. The December 26 browser check reached sign-in, so the authenticated flow was verified for this release using the disposable CI stack.

## Reproduce the demo

1. Sign in to the demo with an existing account. Import `https://github.com/saMM7111/Themis` and wait for a ready snapshot. If the repository already exists, select it in the workspace.
2. Ask “Where is ImportRepositoryForm defined?” Open the source citation and check that the commit, file path, line range, and quoted text match the selected snapshot.
3. Open **Guides**, generate a guide for the same snapshot, inspect a source reference, and download the Markdown. Repeat with a different audience to compare the documents.

[Render and Vercel setup and smoke checks](runbooks/render-vercel.md) · [Linux deployment and database recovery](runbooks/deploy.md) · [Architecture and data flow](architecture/overview.md)

## Verification by phase

| Phase | Evidence |
| --- | --- |
| 1. Foundation | CI builds both apps, migrates disposable PostgreSQL, and checks workspace access boundaries. |
| 2. Import | Chromium imports a public GitHub repository. Integration tests exercise retries and snapshot publication. |
| 3. Indexing | Tests check parsing boundaries, input limits, and source line mappings. |
| 4. Retrieval and answers | The held-out suite checks retrieval, cited source, and abstention. The free demo answers with source excerpts. |
| 5. Documentation | The browser journey opens guide references and exports Markdown. Guide tests cover audience-specific output and sections with missing evidence. |
| 6. Updates and GitHub access | Integration checks exercise refresh, webhook delivery, and private access with a simulated GitHub App installation. Live private imports were deferred. |
| 7. Quality and resilience | The held-out suite passed on its current dataset. The full evaluation and manual review remain open. |
| 8. Deployment and presentation | The public smoke check passed. CI backed up and restored a disposable database after the browser workflow. The API exposes queue metrics and the repository includes alert rules. Continuous monitoring, alert delivery, and production backup and restore remain open. |

The [release-candidate CI run](https://github.com/saMM7111/Themis/actions/runs/51822768783) covers the browser journey, PostgreSQL integration, and restore check.

## Evaluation and remaining release criteria

The 30 held-out questions span three repositories. The suite measured 100% retrieval Recall@10, 85.2% expected citation-range recall across 27 answerable questions, and 3 of 3 appropriate abstentions. All 50 returned quotes matched their snapshot commit, path, lines, and text. The [held-out suite](../evals/heldout/README.md) describes the dataset and reproduction steps.

- Expand the evaluation to 100–150 labeled questions and manually review whether citations support at least 90% of sampled substantive claims. Expected citation-range recall measures evidence coverage. Claim support needs its own review, alongside audience-specific guide quality.
- Compare retrieval variants and measure indexing throughput and model costs using representative repositories. The free demo uses keyword retrieval and source excerpts.
- Verify a real GitHub App installation with access limited to a chosen private repository.
- Verify ongoing production backups and recovery, configure monitoring retention and alert delivery, and trace requests across services and workers. The current free Render database expires January 19, 2027.
