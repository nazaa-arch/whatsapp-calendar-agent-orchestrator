"use client";

import React, { useEffect, useState } from "react";
import type { AgentTask, Channel } from "@/lib/orchestrator";

export default function DashboardPage() {
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [channel, setChannel] = useState<Channel>("whatsapp");
  const [recipient, setRecipient] = useState("+6281234567890");
  const [action, setAction] = useState("send_reminder");
  const [message, setMessage] = useState("Follow-up meeting scheduled for tomorrow 09:00 WIB.");
  const [loading, setLoading] = useState(false);

  async function refresh() {
    const res = await fetch("/api/tasks");
    const data = await res.json();
    setTasks(data.tasks ?? []);
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    try {
      const payload =
        channel === "calendar"
          ? { title: message, start_time: new Date(Date.now() + 3600_000).toISOString() }
          : channel === "email"
            ? { subject: action, body: message }
            : { text: message };
      await fetch("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel, recipient, action, payload }),
      });
      await refresh();
    } finally {
      setLoading(false);
    }
  }

  return (
    <main style={{ maxWidth: 920, margin: "0 auto", padding: "32px 20px" }}>
      <h1 style={{ marginTop: 0 }}>WhatsApp &amp; Calendar AI Agent Orchestrator</h1>
      <p style={{ color: "#9eb0d6" }}>
        Schedule and inspect multi-channel agent jobs backed by a persistent SQLite queue and conversation memory.
      </p>

      <form
        onSubmit={handleSubmit}
        style={{
          display: "grid",
          gap: 12,
          padding: 20,
          borderRadius: 12,
          background: "#131b31",
          marginBottom: 24,
        }}
      >
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <select value={channel} onChange={(e) => setChannel(e.target.value as Channel)}>
            <option value="whatsapp">WhatsApp</option>
            <option value="email">Email</option>
            <option value="calendar">Calendar</option>
          </select>
          <input value={recipient} onChange={(e) => setRecipient(e.target.value)} placeholder="Recipient" required />
          <input value={action} onChange={(e) => setAction(e.target.value)} placeholder="Action" required />
        </div>
        <textarea value={message} onChange={(e) => setMessage(e.target.value)} rows={2} />
        <button type="submit" disabled={loading} style={{ padding: "10px 16px", cursor: "pointer" }}>
          {loading ? "Scheduling..." : "Enqueue Agent Task"}
        </button>
      </form>

      <section>
        <h2>Task Queue ({tasks.length})</h2>
        <div style={{ display: "grid", gap: 12 }}>
          {tasks.map((t) => (
            <div key={t.taskId} style={{ padding: 16, borderRadius: 10, background: "#131b31" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 600 }}>
                <span>
                  [{t.channel.toUpperCase()}] {t.action} &rarr; {t.recipient}
                </span>
                <span>{t.status}</span>
              </div>
              <pre style={{ fontSize: 12, color: "#a9bcdf", overflowX: "auto" }}>
                {JSON.stringify(t.payload, null, 2)}
              </pre>
            </div>
          ))}
        </div>
      </section>
    </main>
  );
}
