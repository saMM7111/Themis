import { randomUUID } from "node:crypto";
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { api, sessionCookie } from "../../../../api-client";
import { ImportProgress } from "../../../repository-forms";
import { GuideForm } from "./guide-form";

type Guide = {
  id: string;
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

const audiences = { developer: "Developer", product: "Product manager", lead: "Tech lead" };
const stages: Record<string, string> = {
  retrieve: "Gathering source", write: "Writing sections", verify: "Checking citations",
};

export default async function GuidesPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ snapshot?: string; guide?: string }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { id } = await params;
  const { snapshot, guide } = await searchParams;
  if (typeof snapshot !== "string") notFound();

  const headers = { Authorization: `Bearer ${token}` };
  const base = `/workspace/repository/${encodeURIComponent(id)}`;
  const response = await api(`/repositories/${encodeURIComponent(id)}/documents?${
    new URLSearchParams({ snapshot_id: snapshot })
  }`, { headers });
  if (response.status === 401) redirect("/");
  if (response.status === 404 || response.status === 422) notFound();
  if (!response.ok) throw new Error("Guides unavailable");
  const guides: Guide[] = await response.json();
  const current = guide && guides.find((item) => item.id === guide);
  if (guide && !current) notFound();

  let sections: Section[] = [];
  if (current && current.status === "completed") {
    const detail = await api(`/documents/${current.id}`, { headers });
    if (detail.status === 401) redirect("/");
    if (!detail.ok) throw new Error("Guide unavailable");
    sections = (await detail.json()).sections;
  }

  return (
    <main className="mx-auto grid max-w-4xl gap-6 p-6">
      <Link className="text-link justify-self-start" href={`${base}?snapshot=${encodeURIComponent(snapshot)}`}>
        Back to source
      </Link>
      <h1 className="text-3xl font-semibold">Documentation</h1>
      <GuideForm key={guide ?? "new"} repository={id} snapshot={snapshot} requestId={randomUUID()} />
      {guides.some((item) => item.status === "queued" || item.status === "running") && <ImportProgress />}
      {guides.length > 0 && (
        <nav aria-label="Generated guides" className="grid gap-2 text-sm">
          {guides.map((item) => (
            <Link key={item.id} aria-current={current && current.id === item.id ? "page" : undefined}
              className="text-link justify-self-start" href={`?${new URLSearchParams({ snapshot, guide: item.id })}`}>
              {audiences[item.audience]} guide · {item.status} · {item.id.slice(0, 6)}
            </Link>
          ))}
        </nav>
      )}
      {current && (
        <article className="grid gap-5">
          <h2 className="text-2xl font-semibold">{audiences[current.audience]} guide</h2>
          <p className="muted text-sm">Indexed commit <code>{current.commit_sha}</code></p>
          {current.status === "failed" && <p role="alert" className="text-red-300">{current.error}</p>}
          {current.status === "queued" && <p role="status">Guide queued</p>}
          {current.status === "running" && <p role="status">{stages[current.stage] ?? "Preparing guide"}</p>}
          {current.status === "completed" && (
            <a className="action secondary justify-self-start" href={`/workspace/guides/${current.id}/download`}>
              Download Markdown
            </a>
          )}
          {sections.map((section) => (
            <section className="grid gap-3 rounded-lg border border-neutral-700 p-4" key={section.title}>
              <h3 className="text-lg font-semibold">{section.title}</h3>
              {section.limitation && <p className="muted">{section.limitation}</p>}
              {section.claims.map(({ text, citation }, index) => (
                <div className="grid gap-2" key={index}>
                  <p className="whitespace-pre-wrap break-words">{text}</p>
                  <Link className="text-link break-all font-mono text-sm" href={`${base}?${new URLSearchParams({
                    snapshot, path: citation.path, from: String(citation.start_line), to: String(citation.end_line),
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
