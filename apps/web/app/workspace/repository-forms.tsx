"use client";

import { useRouter } from "next/navigation";
import { useActionState, useEffect } from "react";
import { importRepository, refreshRepository, removeRepository } from "./repository-actions";

export function ImportRepositoryForm({ workspace }: { workspace: string }) {
  const [error, action, pending] = useActionState(importRepository, null);

  return (
    <form action={action} className="grid max-w-xl gap-3">
      <input type="hidden" name="workspace" value={workspace} />
      <label className="field">
        Public GitHub repository
        <input name="repository" placeholder="owner/repo or GitHub URL" maxLength={200} required />
      </label>
      <label className="field">
        Branch
        <input name="branch" placeholder="Default branch" maxLength={255} />
      </label>
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <button className="action justify-self-start" disabled={pending}>
        {pending ? "Submitting…" : "Import repository"}
      </button>
    </form>
  );
}

export function RefreshRepositoryForm({ repository }: { repository: string }) {
  const [error, action, pending] = useActionState(refreshRepository, null);

  return (
    <form action={action} className="grid justify-items-start gap-2">
      <input type="hidden" name="repository" value={repository} />
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <button className="action secondary" disabled={pending}>
        {pending ? "Submitting…" : "Refresh import"}
      </button>
    </form>
  );
}

export function ImportProgress() {
  const router = useRouter();

  useEffect(() => {
    const timer = window.setInterval(() => router.refresh(), 2500);
    return () => window.clearInterval(timer);
  }, [router]);

  return null;
}

export function RemoveRepositoryForm({ repository, slug }: { repository: string; slug: string }) {
  const [error, action, pending] = useActionState(removeRepository, null);
  return (
    <form action={action} onSubmit={(event) => {
      if (!window.confirm(`Remove ${slug} and its imported source, conversations, and guides from Themis?`)) {
        event.preventDefault();
      }
    }}>
      <input type="hidden" name="repository" value={repository} />
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      <button className="text-sm text-red-300 underline underline-offset-4 disabled:opacity-60" disabled={pending}>
        {pending ? "Removing…" : "Remove from Themis"}
      </button>
    </form>
  );
}
