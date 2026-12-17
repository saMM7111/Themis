import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { signOut } from "../actions";
import { api, sessionCookie } from "../api-client";
import { Repositories } from "./repositories";

async function getWorkspace(token: string) {
  const headers = { Authorization: `Bearer ${token}` };
  const [profile, workspaces] = await Promise.all([
    api("/auth/me", { headers }),
    api("/workspaces", { headers }),
  ]);
  if (profile.status === 401 || workspaces.status === 401) return null;
  if (!profile.ok || !workspaces.ok) throw new Error("Workspace unavailable");

  const user: { email: string } = await profile.json();
  const items: { id: string; name: string }[] = await workspaces.json();
  return { user, items };
}

export default async function WorkspacePage({
  searchParams,
}: {
  searchParams: Promise<{ offset?: string }>;
}) {
  const token = (await cookies()).get(sessionCookie)?.value;
  if (!token) redirect("/");
  const { offset: rawOffset } = await searchParams;
  const offset = /^\d{1,9}$/.test(rawOffset ?? "") ? Number(rawOffset) : 0;
  const data = await getWorkspace(token).catch(() => undefined);
  if (data === null) redirect("/");

  return (
    <main className="mx-auto grid w-full max-w-5xl gap-8 px-5 py-12 sm:px-10">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-4xl font-semibold tracking-tight">Workspaces</h1>
          {data && <p className="muted mt-2">{data.user.email}</p>}
        </div>
        <form action={signOut}>
          <button className="action secondary">Sign out</button>
        </form>
      </div>
      {data ? (
        <ul className="grid gap-8">
          {data.items.map((item) => (
            <li key={item.id} className="grid gap-5">
              <h2 className="text-xl font-semibold">{item.name}</h2>
              <Repositories workspace={item.id} token={token} offset={offset} />
            </li>
          ))}
        </ul>
      ) : (
        <p role="alert" className="panel">Workspace unavailable. Refresh to try again.</p>
      )}
    </main>
  );
}
