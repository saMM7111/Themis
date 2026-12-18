import { randomUUID } from "node:crypto";
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { api, sessionCookie } from "../../../../api-client";
import { QuestionForm } from "./question-form";

type Conversation = { id: string; commit_sha: string; created_at: string };
type Citation = {
  chunk_id: string;
  path: string;
  start_line: number;
  end_line: number;
  commit_sha: string;
  quote: string;
};
type Turn = {
  id: string;
  question: string;
  answer: { claims: { text: string; citation: Citation }[]; limitations: string[] };
};

export default async function ChatPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ snapshot?: string; conversation?: string }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { id } = await params;
  const { snapshot, conversation: requested } = await searchParams;
  if (typeof snapshot !== "string") notFound();

  const base = `/workspace/repository/${encodeURIComponent(id)}`;
  const headers = { Authorization: `Bearer ${token}` };
  const response = await api(`/conversations?${new URLSearchParams({
    repository_id: id, snapshot_id: snapshot,
  })}`, { headers });
  if (response.status === 401) redirect("/");
  if (response.status === 404 || response.status === 422) notFound();
  if (!response.ok) throw new Error("Conversations unavailable");
  const conversations: Conversation[] = await response.json();
  const current = requested && conversations.find((item) => item.id === requested);
  if (requested && !current) notFound();

  let turns: Turn[] = [];
  if (current) {
    const messages = await api(`/conversations/${current.id}/messages`, { headers });
    if (messages.status === 401) redirect("/");
    if (!messages.ok) throw new Error("Messages unavailable");
    turns = await messages.json();
  }

  const source = (citation?: Citation) => `${base}?${new URLSearchParams({
    snapshot,
    ...(citation && { path: citation.path, from: String(citation.start_line), to: String(citation.end_line) }),
  })}`;
  return (
    <main className="mx-auto grid max-w-4xl gap-6 p-6">
      <Link className="text-link justify-self-start" href={source()}>Back to source</Link>
      <h1 className="text-3xl font-semibold">Repository chat</h1>
      {current && <p className="muted text-sm">Indexed commit <code>{current.commit_sha}</code></p>}
      {conversations.length > 0 && (
        <nav className="flex flex-wrap gap-4 text-sm" aria-label="Snapshot conversations">
          <Link className="text-link" href={`?snapshot=${encodeURIComponent(snapshot)}`}>New conversation</Link>
          {conversations.map((item) => <Link key={item.id} className="text-link"
            aria-current={current && current.id === item.id ? "page" : undefined}
            href={`?${new URLSearchParams({ snapshot, conversation: item.id })}`}>
              {item.created_at.slice(0, 16).replace("T", " ")} UTC · {item.id.slice(0, 4)}
          </Link>)}
        </nav>
      )}
      {turns.length > 0 && (
        <ol className="grid gap-5">
          {turns.map((turn) => (
            <li key={turn.id} className="grid gap-4 rounded-lg border border-neutral-700 p-4">
              <h2 className="break-words font-semibold">{turn.question}</h2>
              {turn.answer.claims.map(({ text, citation }, index) => (
                <div className="grid gap-2" key={`${citation.chunk_id}-${index}`}>
                  <p className="whitespace-pre-wrap break-words">{text}</p>
                  <Link className="text-link break-all font-mono text-sm" href={source(citation)}>
                    {citation.path}:{citation.start_line}–{citation.end_line}
                  </Link>
                  <pre className="overflow-auto rounded border border-neutral-700 p-3 text-xs"><code>
                    {citation.quote}
                  </code></pre>
                </div>
              ))}
              {turn.answer.limitations.map((note) => <p key={note} className="muted text-sm">{note}</p>)}
            </li>
          ))}
        </ol>
      )}
      <QuestionForm key={turns.at(-1)?.id ?? "empty"} repository={id} snapshot={snapshot}
        conversation={current ? current.id : undefined} requestId={randomUUID()} />
    </main>
  );
}
