"use client";

import { useActionState } from "react";
import { generateGuide } from "./actions";

export function GuideForm({ repository, snapshot, requestId }: {
  repository: string; snapshot: string; requestId: string;
}) {
  const [error, action, pending] = useActionState(generateGuide, null);
  return (
    <form action={action} className="flex flex-wrap items-end gap-3">
      <input type="hidden" name="repository" value={repository} />
      <input type="hidden" name="snapshot" value={snapshot} />
      <input type="hidden" name="request_id" value={requestId} />
      <label className="field">
        Guide audience
        <select name="audience" className="rounded-md border border-neutral-600 bg-neutral-950 p-3">
          <option value="developer">Developer</option>
          <option value="product">Product manager</option>
          <option value="lead">Tech lead</option>
        </select>
      </label>
      <button className="action" disabled={pending}>{pending ? "Queuing…" : "Generate guide"}</button>
      {error && <p role="alert" className="basis-full text-sm text-red-300">{error}</p>}
    </form>
  );
}
