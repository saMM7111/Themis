import { randomUUID } from "node:crypto";
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { api, sessionCookie } from "../../../../api-client";
import { ImportProgress } from "../../../repository-forms";
import { GuideForm } from "./guide-form";

type Guide = {
  id: string;
  repository_id: string;
  snapshot_id: string;
  audience: "developer" | "product" | "lead";
  status: string;
  stage: string;
  commit_sha: string;
  completed_at: string | null;
  error: string | null;
};

type Section = {
  title: string;
  claims: { text: string; citation: { path: string; start_line: number; end_line: number; quote: string } }[];
  limitation: string | null;
};

type GuideDetail = Guide & {
  sections: Section[] | null;
  freshness: {
    status: "current" | "unchanged" | "stale" | "unknown";
    latest_snapshot_id: string;
    latest_commit_sha: string;
    changed_paths: string[];
    missing_paths: string[];
  } | null;
};

const audiences = { developer: "Developer", product: "Product manager", lead: "Tech lead" };
const stages: Record<string, string> = {
  retrieve: "Gathering source", write: "Writing sections", verify: "Checking citations",
};

export default async function GuidesPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ snapshot?: string; guide?: string; offset?: string }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { id } = await params;
  const { snapshot, guide, offset: rawOffset } = await searchParams;
  if (typeof snapshot !== "string") notFound();
  const offset = /^\d{1,9}$/.test(rawOffset ?? "") ? Number(rawOffset) : 0;

  const headers = { Authorization: `Bearer ${token}` };
  const base = `/workspace/repository/${encodeURIComponent(id)}`;
  const [response, detail] = await Promise.all([
    api(`/repositories/${encodeURIComponent(id)}/documents?${
      new URLSearchParams({ snapshot_id: snapshot, include_history: "true", offset: String(offset) })
    }`, { headers }),
    typeof guide === "string" ? api(`/documents/${encodeURIComponent(guide)}`, { headers }) : null,
  ]);
  if (response.status === 401 || detail?.status === 401) redirect("/");
  if (response.status === 404 || response.status === 422) notFound();
  if (!response.ok) throw new Error("Guides unavailable");
  if (detail?.status === 404 || detail?.status === 422) notFound();
  if (detail && !detail.ok) throw new Error("Guide unavailable");
  const guides: Guide[] = await response.json();
  const current: GuideDetail | null = detail ? await detail.json() : null;
  if (current && current.repository_id !== id) notFound();
  const freshness = current?.freshness;
  const affected = new Set([...(freshness?.changed_paths ?? []), ...(freshness?.missing_paths ?? [])]);
  const historyUrl = (nextOffset: number, selected?: string) =>
    `?${new URLSearchParams({ snapshot, offset: String(nextOffset), ...(selected && { guide: selected }) })}`;

  return (
    <main className="mx-auto grid max-w-4xl gap-6 p-6">
      <Link className="text-link justify-self-start" href={`${base}?snapshot=${encodeURIComponent(snapshot)}`}>
        Back to source
      </Link>
      <h1 className="text-3xl font-semibold">Documentation</h1>
      <GuideForm key={guide ?? "new"} repository={id} snapshot={snapshot} requestId={randomUUID()} />
      {[...guides, ...(current ? [current] : [])]
        .some((item) => item.status === "queued" || item.status === "running") && <ImportProgress />}
      {guides.length > 0 && (
        <nav aria-label="Generated guides" className="grid gap-2 text-sm">
          {guides.map((item) => (
            <Link key={item.id} aria-current={current && current.id === item.id ? "page" : undefined}
              className="text-link justify-self-start" href={historyUrl(offset, item.id)}>
              {audiences[item.audience]} guide · {item.status} · {item.commit_sha.slice(0, 8)}
            </Link>
          ))}
          <div className="flex gap-3">
            {offset > 0 && <Link className="text-link" href={historyUrl(offset - 30, current?.id)}>Previous</Link>}
            {guides.length === 30 && <Link className="text-link"
              href={historyUrl(offset + 30, current?.id)}>Next</Link>}
          </div>
        </nav>
      )}
      {current && (
        <article className="grid gap-5">
          <h2 className="text-2xl font-semibold">{audiences[current.audience]} guide</h2>
          <p className="muted text-sm">Indexed commit <code>{current.commit_sha}</code></p>
          {freshness && freshness.status !== "current" && (
            <div className="grid gap-2 border-l-2 border-lime-400/60 pl-3 text-sm">
              <p>{freshness.status === "stale" ? "Cited source changed or is missing in the current snapshot."
                : freshness.status === "unchanged" ? "Cited files are unchanged in the current snapshot."
                : "This guide has no comparable citations for the current snapshot."}</p>
              {[...freshness.changed_paths, ...freshness.missing_paths].map((path) => (
                <p key={path} className="muted break-all font-mono">{path} · {
                  freshness.missing_paths.includes(path) ? "missing" : "changed"
                }</p>
              ))}
              <Link className="text-link justify-self-start" href={`${base}/guides?${new URLSearchParams({
                snapshot: freshness.latest_snapshot_id,
              })}`}>Open current snapshot guides · {freshness.latest_commit_sha.slice(0, 8)}</Link>
            </div>
          )}
          {current.status === "failed" && <p role="alert" className="text-red-300">{current.error}</p>}
          {current.status === "queued" && <p role="status">Guide queued</p>}
          {current.status === "running" && <p role="status">{stages[current.stage] ?? "Preparing guide"}</p>}
          {current.status === "completed" && (
            <a className="action secondary justify-self-start" href={`/workspace/guides/${current.id}/download`}>
              Download Markdown
            </a>
          )}
          {(current.sections ?? []).map((section) => (
            <section className="grid gap-3 rounded-lg border border-neutral-700 p-4" key={section.title}>
              <h3 className="text-lg font-semibold">{section.title}</h3>
              {section.claims.some(({ citation }) => affected.has(citation.path)) && (
                <p className="muted text-sm">This section cites changed or missing source.</p>
              )}
              {section.limitation && <p className="muted">{section.limitation}</p>}
              {section.claims.map(({ text, citation }, index) => (
                <div className="grid gap-2" key={index}>
                  <p className="whitespace-pre-wrap break-words">{text}</p>
                  <Link className="text-link break-all font-mono text-sm" href={`${base}?${new URLSearchParams({
                    snapshot: current.snapshot_id, path: citation.path,
                    from: String(citation.start_line), to: String(citation.end_line),
                  })}`}>
                    {citation.path}:{citation.start_line}–{citation.end_line}
                  </Link>
                  <details>
                    <summary className="muted cursor-pointer text-sm">View excerpt</summary>
                    <pre className="mt-2 overflow-auto rounded border border-neutral-700 p-3 text-xs"><code>
                      {citation.quote}
                    </code></pre>
                  </details>
                </div>
              ))}
            </section>
          ))}
        </article>
      )}
    </main>
  );
}
