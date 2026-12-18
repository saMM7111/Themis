"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { api, sessionCookie } from "../../../../api-client";

export async function sendQuestion(_previous: string | null, form: FormData): Promise<string | null> {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const repo = form.get("repository");
  const snapshot = form.get("snapshot");
  const existing = form.get("conversation");
  const requestId = form.get("request_id");
  const text = form.get("question");
  if (typeof repo !== "string" || typeof snapshot !== "string" || typeof requestId !== "string"
      || typeof text !== "string" || !text.trim()) return "Enter a question about this repository.";

  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  let conversation = typeof existing === "string" ? existing : "";
  let response: Response;
  try {
    if (!conversation) {
      const created = await api("/conversations", {
        method: "POST", headers,
        body: JSON.stringify({ repository_id: repo, snapshot_id: snapshot, request_id: requestId }),
      });
      if (!created.ok) return "Could not start a conversation for this snapshot.";
      conversation = (await created.json()).id;
    }
    response = await api(`/conversations/${encodeURIComponent(conversation)}/messages`, {
      method: "POST", headers, body: JSON.stringify({ text, request_id: requestId }),
    }, 60_000);
  } catch {
    return "The answer service is unavailable. Check the conversation before retrying.";
  }
  if (response.status === 401) redirect("/");
  if (response.status === 409) return "This snapshot is still indexing or the request was already used.";
  if (response.status === 422) return "Enter a question in 300 characters or fewer.";
  if (!response.ok) return "Could not verify an answer. Try again shortly.";
  redirect(`/workspace/repository/${encodeURIComponent(repo)}/chat?${
    new URLSearchParams({ snapshot, conversation })
  }`);
}
