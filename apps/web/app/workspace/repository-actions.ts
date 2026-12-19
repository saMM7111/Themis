"use server";

import { revalidatePath } from "next/cache";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { api, sessionCookie } from "../api-client";

export async function removeRepository(_previous: string | null, form: FormData): Promise<string | null> {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const repository = form.get("repository");
  if (typeof repository !== "string") return "Repository unavailable.";

  let response: Response;
  try {
    response = await api(`/repositories/${encodeURIComponent(repository)}`, {
      method: "DELETE", headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    return "Could not remove the repository. Refresh the workspace and try again.";
  }
  if (response.status === 401) redirect("/");
  if (!response.ok) return "Could not remove the repository.";
  revalidatePath("/workspace");
  return null;
}

export async function importRepository(
  _previous: string | null,
  form: FormData,
): Promise<string | null> {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");

  const workspace = form.get("workspace");
  const repository = form.get("repository");
  const branch = form.get("branch");
  if ([workspace, repository, branch].some((value) => typeof value !== "string")) {
    return "Enter a GitHub repository.";
  }

  let response: Response;
  try {
    response = await api(`/workspaces/${encodeURIComponent(String(workspace))}/repositories`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ repository, branch }),
    });
  } catch {
    return "The import service is unavailable. Try again shortly.";
  }
  if (response.status === 401) redirect("/");
  if (response.status === 422) return "Enter a GitHub owner/repo or URL and a valid branch.";
  if (!response.ok) return "Could not start the import.";

  revalidatePath("/workspace");
  return null;
}

export async function refreshRepository(
  _previous: string | null,
  form: FormData,
): Promise<string | null> {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const repository = form.get("repository");
  if (typeof repository !== "string") return "Repository unavailable.";

  let response: Response;
  try {
    response = await api(`/repositories/${encodeURIComponent(repository)}/index`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    return "The import service is unavailable. Try again shortly.";
  }
  if (response.status === 401) redirect("/");
  if (!response.ok) return "Could not start the import.";

  revalidatePath("/workspace");
  return null;
}
