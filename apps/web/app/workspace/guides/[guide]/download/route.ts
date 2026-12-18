import { cookies } from "next/headers";
import { api, sessionCookie } from "../../../../api-client";

export async function GET(_request: Request, context: { params: Promise<{ guide: string }> }) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) return new Response("Sign in required", { status: 401 });
  const { guide } = await context.params;
  const response = await api(`/documents/${encodeURIComponent(guide)}/export`, {
    headers: { Authorization: `Bearer ${token}` },
  }).catch(() => null);
  if (!response) return new Response("Document unavailable", { status: 502 });
  if (!response.ok) return new Response("Document unavailable", { status: response.status });
  return new Response(response.body, {
    headers: {
      "Content-Type": response.headers.get("Content-Type") ?? "text/markdown",
      "Content-Disposition": response.headers.get("Content-Disposition") ?? 'attachment; filename="guide.md"',
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
