import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { api, sessionCookie } from "../../../api-client";

type FileEntry = { path: string; language: string; line_count: number };
type Match = {
  id: string;
  path: string;
  symbol: string | null;
  start_line: number;
  end_line: number;
  content: string;
};
type Overview = {
  snapshot: { commit_sha: string; file_count: number; skipped_count: number; failed_count: number };
  languages: { language: string; files: number }[];
  modules: string[];
  manifests: string[];
  entry_point_candidates: string[];
};

const numberParam = (value: string | undefined, fallback: number) =>
  /^\d{1,9}$/.test(value ?? "") ? Number(value) : fallback;

export default async function RepositorySource({
  params, searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{
    snapshot?: string; path?: string; offset?: string; q?: string; from?: string; to?: string;
  }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { id } = await params;
  const query = await searchParams;
  const offset = numberParam(query.offset, 0);
  const firstLine = Math.max(1, numberParam(query.from, 1));
  const highlightEnd = numberParam(query.to, 0);
  const headers = { Authorization: `Bearer ${token}` };
  const base = `/repositories/${encodeURIComponent(id)}`;
  const snapshot = typeof query.snapshot === "string" ? query.snapshot : "";
  const path = typeof query.path === "string" ? query.path : "";
  const phrase = typeof query.q === "string" ? query.q.trim().slice(0, 300) : "";
  const apiQuery = new URLSearchParams(snapshot ? { snapshot_id: snapshot } : {});
  const href = (nextOffset: number, nextPath?: string, from?: number, to?: number) =>
    `?${new URLSearchParams({
      ...(snapshot && { snapshot }),
      ...(nextPath && { path: nextPath }),
      ...(phrase && { q: phrase }),
      ...(from && { from: String(from) }),
      ...(to && { to: String(to) }),
      offset: String(nextOffset),
    })}`;

  const [tree, file, search, overview] = await Promise.all([
    api(`${base}/tree?${apiQuery}&offset=${offset}`, { headers }),
    path ? api(`${base}/files?${apiQuery}&path=${encodeURIComponent(path)}`, { headers }) : null,
    phrase ? api("/search", {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ repository_id: id, snapshot_id: snapshot || undefined, query: phrase }),
    }) : null,
    !path && !phrase ? api(`${base}/overview?${apiQuery}`, { headers }) : null,
  ]);
  if (tree.status === 401 || file?.status === 401 || search?.status === 401) redirect("/");
  if (tree.status === 404 || file?.status === 404) notFound();
  if (!tree.ok || (file && !file.ok)) throw new Error("Source unavailable");

  const files: FileEntry[] = await tree.json();
  const selected: (FileEntry & { content: string }) | null = file ? await file.json() : null;
  const matches: Match[] = search?.ok ? (await search.json()).hits : [];
  const inventory: Overview | null = overview?.ok ? await overview.json() : null;
  const lines = selected?.content.split("\n").slice(firstLine - 1, firstLine + 249) ?? [];

  return (
    <main className="mx-auto grid max-w-7xl gap-6 p-6">
      <Link href="/workspace" className="text-link justify-self-start">Back to workspaces</Link>
      <h1 className="text-3xl font-semibold">Repository source</h1>
      {snapshot && <Link className="text-link justify-self-start"
        href={`/workspace/repository/${encodeURIComponent(id)}/chat?${new URLSearchParams({ snapshot })}`}>
        Ask about this snapshot
      </Link>}
      {snapshot && <Link className="text-link justify-self-start"
        href={`/workspace/repository/${encodeURIComponent(id)}/guides?${new URLSearchParams({ snapshot })}`}>
        Generate documentation
      </Link>}
      {inventory && (
        <section aria-labelledby="overview" className="grid gap-2 text-sm">
          <h2 id="overview" className="text-xl font-semibold">Snapshot overview</h2>
          <p className="muted">
            <code className="break-all">{inventory.snapshot.commit_sha}</code>
            {" · "}{inventory.snapshot.file_count} files · {inventory.snapshot.skipped_count} skipped
            {" · "}{inventory.snapshot.failed_count} failed
          </p>
          <p>Languages and formats · {inventory.languages.map((item) => `${item.language} (${item.files})`).join(", ")}</p>
          <p className="break-all">Top-level directories · {inventory.modules.join(", ")}</p>
          {inventory.manifests.length > 0 && (
            <p className="break-all">Manifests · {inventory.manifests.join(", ")}</p>
          )}
          {inventory.entry_point_candidates.length > 0 && (
            <p className="break-all">Possible entry points · {inventory.entry_point_candidates.join(", ")}</p>
          )}
        </section>
      )}
      <form className="flex flex-wrap items-end gap-3">
        {snapshot && <input type="hidden" name="snapshot" value={snapshot} />}
        <label className="field w-full max-w-md">
          Search source
          <input type="search" name="q" defaultValue={phrase} maxLength={300}
            placeholder="Try a function name or words from the code" required />
        </label>
        <button className="action">Search</button>
      </form>
      {search && (
        <section aria-labelledby="search-results" className="grid gap-3">
          <h2 id="search-results" className="text-xl font-semibold">Search results</h2>
          {matches.length > 0 ? (
            <ul className="grid gap-3">
              {matches.map((match) => (
                <li key={match.id} className="grid gap-1">
                  <Link className="text-link break-all font-mono text-sm"
                    href={href(offset, match.path, match.start_line, match.end_line)}>
                    {match.symbol ?? match.path} · {match.path}:{match.start_line}–{match.end_line}
                  </Link>
                  <pre className="overflow-auto rounded-lg border border-neutral-700 p-3 text-xs">
                    <code>{match.content}</code>
                  </pre>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">
              {search.status === 409 ? "This snapshot is still indexing. Try again shortly."
                : search.status === 422 ? "Enter a name or words to search for."
                : search.ok ? "No matching source." : "Search unavailable."}
            </p>
          )}
        </section>
      )}
      <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,3fr)]">
        <nav aria-label="Repository files" className="grid content-start gap-4">
          {files.length === 0 && <p className="muted">No files on this page.</p>}
          <ul className="grid gap-2 break-all font-mono text-sm">
            {files.map((entry) => (
              <li key={entry.path}>
                <Link
                  className="text-link"
                  aria-current={path === entry.path ? "page" : undefined}
                  href={href(offset, entry.path)}
                >
                  {entry.path}
                </Link>
              </li>
            ))}
          </ul>
          <div className="flex gap-4 text-sm">
            {offset > 0 && <Link className="text-link" href={href(Math.max(0, offset - 100), path)}>Previous</Link>}
            {files.length === 100 && <Link className="text-link" href={href(offset + 100, path)}>Next</Link>}
          </div>
        </nav>
        {selected ? (
          <section className="min-w-0">
            <h2 className="mb-3 break-all font-mono">{selected.path}</h2>
            <ol className="overflow-auto rounded-lg border border-neutral-700 p-4 font-mono text-sm"
              start={firstLine}>
              {lines.slice(0, Math.max(0, selected.line_count - firstLine + 1)).map((line, index) => (
                <li className={`flex gap-4 ${firstLine + index <= highlightEnd ? "bg-lime-400/15" : ""}`}
                  key={firstLine + index}>
                  <span className="muted w-12 shrink-0 text-right select-none">{firstLine + index}</span>
                  <code className="whitespace-pre">{line}</code>
                </li>
              ))}
            </ol>
            <nav aria-label="Source line pages" className="mt-3 flex gap-4 text-sm">
              {firstLine > 1 && <Link className="text-link"
                href={href(offset, path, Math.max(1, firstLine - 250))}>Previous lines</Link>}
              {firstLine + 249 < selected.line_count && <Link className="text-link"
                href={href(offset, path, firstLine + 250)}>Next lines</Link>}
            </nav>
          </section>
        ) : <p className="muted">Choose a file to read its source.</p>}
      </div>
    </main>
  );
}
