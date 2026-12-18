"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { api, sessionCookie } from "../../../../api-client";

export async function generateGuide(_previous: string | null, form: FormData): Promise<string | null> {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const repository = form.get("repository");
  const snapshot = form.get("snapshot");
  const audience = form.get("audience");
  const requestId = form.get("request_id");
  if (typeof repository !== "string" || typeof snapshot !== "string"
      || typeof audience !== "string" || typeof requestId !== "string") return "Choose an audience.";

  let response: Response;
  try {
    response = await api(`/repositories/${encodeURIComponent(repository)}/documents`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ snapshot_id: snapshot, audience, request_id: requestId }),
    });
  } catch {
    return "Documentation generation is unavailable. Try again shortly.";
  }
  if (response.status === 401) redirect("/");
  if (response.status === 409) return "Source is still indexing or this request was already used.";
  if (!response.ok) return "Could not start the guide.";
  const guide = (await response.json()).id;
  redirect(`/workspace/repository/${encodeURIComponent(repository)}/guides?${
    new URLSearchParams({ snapshot, guide })
  }`);
}
