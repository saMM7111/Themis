import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "Themis | Code analysis & documentation",
  description: "A workspace for understanding and documenting codebases.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="site-header">
          <Link href="/" className="brand">
            <span className="brand-mark" aria-hidden="true">T</span>
            Themis
          </Link>
          <span className="header-label">Code intelligence</span>
        </header>
        {children}
      </body>
    </html>
  );
}
