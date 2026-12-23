# Held-out evaluation

The transit, gallery, and lending fixtures contain 30 manually labeled
questions. Each fixture pins its evidence to line ranges in `source/`. This
set was added after the search and local answer behavior was established.
Use the development fixtures under `evals/questions/` when tuning.

In GitHub Actions, open **Checks → postgres** and read the output of the
PostgreSQL integration step. The integration test seeds fresh snapshots, runs
the lexical search and source-excerpt answer paths, checks each returned quote
against its snapshot, and removes the seeded repositories. The fixtures do
not require GitHub credentials, embeddings, or a hosted model.

Recall@10 measures how many expected source ranges appear among ten retrieval
hits. Citation recall measures those ranges in the citations returned with
answers. Quote verification confirms the cited path, commit, line range, and
source text. Human assessment of whether each claim follows from its citation
requires a separate review. This suite contains three unanswerable questions
and reports the abstention rate for those questions.

## Baseline

The December 23, 2026 run used the pinned local Docker stack with PostgreSQL
and the source-excerpt answer mode.

| Fixture | Cases | Retrieval Recall@10 | Citation recall | Abstention | Verified quotes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Transit | 10 | 100% | 88.9% | 1 of 1 | 18 |
| Gallery | 10 | 100% | 77.8% | 1 of 1 | 18 |
| Lending | 10 | 100% | 88.9% | 1 of 1 | 14 |

The 27 answerable questions had 85.2% average citation recall. All 50
returned quotes passed verification. The three unanswerable questions are
too few to establish production abstention reliability. The documented
100–150 question release evaluation and human claim review remain open.
