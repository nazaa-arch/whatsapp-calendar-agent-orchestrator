import type { Metadata } from "next";
import React from "react";

export const metadata: Metadata = {
  title: "WhatsApp & Calendar AI Agent Orchestrator",
  description: "Inspect and schedule multi-channel AI agent tasks across WhatsApp, Email, and Calendar.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "system-ui, sans-serif", margin: 0, background: "#0b1020", color: "#e8eefc" }}>
        {children}
      </body>
    </html>
  );
}
