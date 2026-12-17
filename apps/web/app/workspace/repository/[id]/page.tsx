import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { api, sessionCookie } from "../../../api-client";

type FileEntry = { path: string; language: string; line_count: number };

export default async function RepositorySource({
  params, searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ snapshot?: string; path?: string; offset?: string }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { id } = await params;
  const query = await searchParams;
  const offset = /^\d{1,9}$/.test(query.offset ?? "") ? Number(query.offset) : 0;
  const headers = { Authorization: `Bearer ${token}` };
  const base = `/repositories/${encodeURIComponent(id)}`;
  const snapshot = typeof query.snapshot === "string" ? query.snapshot : "";
  const path = typeof query.path === "string" ? query.path : "";
  const apiQuery = new URLSearchParams(snapshot ? { snapshot_id: snapshot } : {});
  const href = (nextOffset: number, nextPath?: string) =>
    `?${new URLSearchParams({
      ...(snapshot && { snapshot }),
      ...(nextPath && { path: nextPath }),
      offset: String(nextOffset),
    })}`;

  const [tree, file] = await Promise.all([
    api(`${base}/tree?${apiQuery}&offset=${offset}`, { headers }),
    path ? api(`${base}/files?${apiQuery}&path=${encodeURIComponent(path)}`, { headers }) : null,
  ]);
  if (tree.status === 401 || file?.status === 401) redirect("/");
  if (tree.status === 404 || file?.status === 404) notFound();
  if (!tree.ok || (file && !file.ok)) throw new Error("Source unavailable");

  const files: FileEntry[] = await tree.json();
  const selected: (FileEntry & { content: string }) | null = file ? await file.json() : null;

  return (
    <main className="mx-auto grid max-w-7xl gap-6 p-6">
      <Link href="/workspace" className="text-link justify-self-start">Back to workspaces</Link>
      <h1 className="text-3xl font-semibold">Repository source</h1>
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
            <pre className="overflow-auto rounded-lg border border-neutral-700 p-4 text-sm">
              <code>{selected.content}</code>
            </pre>
          </section>
        ) : <p className="muted">Choose a file to read its source.</p>}
      </div>
    </main>
  );
}
