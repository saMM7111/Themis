import "server-only";

export const sessionCookie = "themis_session";

function defaultTimeout() {
  const configured = Number(process.env.API_TIMEOUT_MS);
  return Number.isInteger(configured) && configured > 0 && configured <= 120_000
    ? configured
    : 10_000;
}

export async function api(path: string, init: RequestInit = {}, timeout = defaultTimeout()) {
  const baseUrl = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
  return fetch(new URL(path, baseUrl), {
    ...init,
    cache: "no-store",
    signal: AbortSignal.timeout(timeout),
  });
}
