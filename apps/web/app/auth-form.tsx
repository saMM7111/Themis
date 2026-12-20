"use client";

import { useActionState } from "react";
import Link from "next/link";
import { authenticate } from "./actions";

export function AuthForm({ signup, registrationOpen }: { signup: boolean; registrationOpen: boolean }) {
  const [error, action, pending] = useActionState(authenticate, null);

  return (
    <section className="panel grid gap-5" aria-labelledby="account-heading">
      <h2 id="account-heading" className="text-2xl font-semibold tracking-tight">
        {signup ? "Create an account" : "Sign in to Themis"}
      </h2>
      <form action={action} className="grid gap-4">
        <input type="hidden" name="mode" value={signup ? "register" : "login"} />
        <label className="field">
          Email
          <input type="email" name="email" autoComplete="email" maxLength={254} required />
        </label>
        <label className="field">
          Password
          <input
            type="password"
            name="password"
            autoComplete={signup ? "new-password" : "current-password"}
            minLength={12}
            maxLength={128}
            aria-describedby={signup ? "password-hint" : undefined}
            required
          />
        </label>
        {signup && <p id="password-hint" className="muted text-sm">Use at least 12 characters.</p>}
        {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
        <button className="action" disabled={pending}>
          {pending ? "Please wait…" : signup ? "Create account" : "Sign in"}
        </button>
      </form>
      {registrationOpen && <p className="muted text-sm">
        {signup ? "Already have an account? " : "New to Themis? "}
        <Link className="text-link" href={signup ? "/" : "/?mode=register"}>
          {signup ? "Sign in" : "Create an account"}
        </Link>
      </p>}
    </section>
  );
}
