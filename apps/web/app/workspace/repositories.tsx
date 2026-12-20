import Link from "next/link";
import { api } from "../api-client";
import { ImportProgress, ImportRepositoryForm, RefreshRepositoryForm, RemoveRepositoryForm } from "./repository-forms";

type Repository = {
  id: string;
  slug: string;
  branch: string;
  indexing: boolean;
  private: boolean;
  access_blocked: boolean;
  job: {
    status: string;
    branch: string | null;
    error: string | null;
  } | null;
  active_snapshot: {
    id: string;
    commit_sha: string;
    file_count: number;
    skipped_count: number;
    failed_count: number;
    size_bytes: number;
  } | null;
};

const jobStatus: Record<string, string> = {
  queued: "Queued",
  resolving: "Resolving branch",
  fetching: "Fetching and filtering source",
  saving: "Saving snapshot",
  completed: "Imported",
  failed: "Import failed",
};

const isPending = ({ job, indexing }: Repository) =>
  indexing || (job !== null && !["completed", "failed"].includes(job.status));

export async function Repositories({
  workspace, token, offset,
}: {
  workspace: string;
  token: string;
  offset: number;
}) {
  const response = await api(`/workspaces/${workspace}/repositories?offset=${offset}`, {
    headers: { Authorization: `Bearer ${token}` },
  }).catch(() => undefined);
  const items: Repository[] | null = response?.ok ? await response.json() : null;

  return (
    <>
      <ImportRepositoryForm workspace={workspace} />
      {!items ? (
        <p role="alert" className="text-red-300">Repositories unavailable. Refresh to retry.</p>
      ) : items.length === 0 ? (
        <p className="muted text-sm">No repositories on this page.</p>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2">
          {items.map((item) => (
            <li key={item.id} className="panel grid gap-3">
              <div>
                <h3 className="break-all text-lg font-semibold">{item.slug}</h3>
                <p className="muted break-all text-sm">
                  {item.private && "GitHub App · "}{item.job?.branch || item.branch || "Default branch"}
                </p>
              </div>
              <p className="text-sm" aria-live="polite">
                {item.access_blocked ? "GitHub App access unavailable"
                  : item.job && (jobStatus[item.job.status] ?? item.job.status)}
              </p>
              {item.indexing && <p className="muted text-sm">Indexing the latest import…</p>}
              {item.job?.error && <p className="text-sm text-red-300">{item.job.error}</p>}
              {item.active_snapshot && (
                <div className="grid gap-1 text-sm">
                  <p className="muted">
                    Commit <code>{item.active_snapshot.commit_sha.slice(0, 12)}</code>
                  </p>
                  <p className="muted">
                    {item.active_snapshot.file_count} files · {item.active_snapshot.skipped_count} skipped
                    {" · "}{item.active_snapshot.failed_count} failed
                  </p>
                  <Link
                    className="text-link"
                    href={`/workspace/repository/${item.id}?snapshot=${item.active_snapshot.id}`}
                  >
                    Browse source
                  </Link>
                </div>
              )}
              {!item.access_blocked && !isPending(item) && <RefreshRepositoryForm repository={item.id} />}
              <RemoveRepositoryForm repository={item.id} slug={item.slug} />
            </li>
          ))}
        </ul>
      )}
      {items?.some(isPending) && <ImportProgress />}
      {items && (offset > 0 || items.length === 30) && (
        <nav aria-label="Repository pages" className="flex gap-4 text-sm">
          {offset > 0 && <Link className="text-link" href={`?offset=${offset - 30}`}>Previous</Link>}
          {items.length === 30 && <Link className="text-link" href={`?offset=${offset + 30}`}>Next</Link>}
        </nav>
      )}
    </>
  );
}
