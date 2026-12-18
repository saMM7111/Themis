import "server-only";

export const sessionCookie = "themis_session";

export async function api(path: string, init: RequestInit = {}, timeout = 10_000) {
  const baseUrl = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
  return fetch(new URL(path, baseUrl), {
    ...init,
    cache: "no-store",
    signal: AbortSignal.timeout(timeout),
  });
}
