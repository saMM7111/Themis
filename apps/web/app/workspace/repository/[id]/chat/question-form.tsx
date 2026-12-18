"use client";

import { useActionState } from "react";
import { sendQuestion } from "./actions";

export function QuestionForm({ repository, snapshot, conversation, requestId }: {
  repository: string; snapshot: string; conversation?: string; requestId: string;
}) {
  const [error, action, pending] = useActionState(sendQuestion, null);

  return (
    <form action={action} className="grid gap-3">
      <input type="hidden" name="repository" value={repository} />
      <input type="hidden" name="snapshot" value={snapshot} />
      <input type="hidden" name="conversation" value={conversation ?? ""} />
      <input type="hidden" name="request_id" value={requestId} />
      <label className="field">
        {conversation ? "Ask a follow-up" : "Ask about the repository"}
        <textarea name="question" maxLength={300} rows={3} required
          className="w-full rounded-md border border-neutral-600 bg-neutral-950 p-3"
          placeholder="Where does the code validate a signature?" />
      </label>
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <button className="action justify-self-start" disabled={pending}>
        {pending ? "Checking source…" : "Ask question"}
      </button>
    </form>
  );
}
