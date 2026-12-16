import { AuthForm } from "./auth-form";

export default async function Home({
  searchParams,
}: {
  searchParams: Promise<{ mode?: string }>;
}) {
  const signup = (await searchParams).mode === "register";
  return (
    <main className="auth-layout">
      <section className="intro">
        <p className="kicker">Themis workspace</p>
        <h1>Understand your codebase.</h1>
        <p className="muted">A workspace for exploring source code and documenting how software works.</p>
      </section>
      <div className="auth-panel">
        <AuthForm key={String(signup)} signup={signup} />
      </div>
    </main>
  );
}
