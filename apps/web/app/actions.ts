"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { api, sessionCookie } from "./api-client";

export async function authenticate(
  _previous: string | null,
  form: FormData,
): Promise<string | null> {
  const signup = form.get("mode") === "register";
  const email = form.get("email");
  const password = form.get("password");
  if (typeof email !== "string" || typeof password !== "string") {
    return "Enter your email and password.";
  }

  try {
    const response = await api(signup ? "/auth/register" : "/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (response.status === 401) return "Invalid email or password.";
    if (signup && response.status === 403) return "Account registration is closed.";
    if (response.status === 409) return "An account already uses this email.";
    if (response.status === 422) return "Enter a valid email and a password of 12 to 128 characters.";
    if (!response.ok) return "The service is unavailable. Try again shortly.";
    const token: { access_token: string; expires_in: number } = await response.json();
    (await cookies()).set(sessionCookie, token.access_token, {
      httpOnly: true,
      sameSite: "lax",
      secure: process.env.COOKIE_SECURE !== "false",
      path: "/",
      maxAge: token.expires_in,
    });
  } catch {
    return "The service is unavailable. Try again shortly.";
  }
  redirect("/workspace");
}

export async function signOut() {
  (await cookies()).delete(sessionCookie);
  redirect("/");
}
