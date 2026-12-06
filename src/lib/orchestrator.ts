export type Channel = "whatsapp" | "email" | "calendar";
export type TaskStatus = "pending" | "completed" | "failed";

export interface AgentTask {
  taskId: string;
  channel: Channel;
  recipient: string;
  action: string;
  payload: Record<string, unknown>;
  status: TaskStatus;
  scheduledFor: string;
  createdAt: string;
}

const taskStore: AgentTask[] = [
  {
    taskId: "tsk_demo0001",
    channel: "whatsapp",
    recipient: "+6281234567890",
    action: "send_reminder",
    payload: { text: "Reminder: Client kickoff meeting in 15 minutes." },
    status: "completed",
    scheduledFor: "2026-12-06T09:00:00Z",
    createdAt: "2026-12-06T08:45:00Z",
  },
  {
    taskId: "tsk_demo0002",
    channel: "calendar",
    recipient: "ops@company.id",
    action: "create_event",
    payload: { title: "Weekly AI Ops Sync", start_time: "2026-12-07T02:00:00Z", duration_minutes: 30 },
    status: "pending",
    scheduledFor: "2026-12-07T01:30:00Z",
    createdAt: "2026-12-06T10:00:00Z",
  },
];

export function listTasks(): AgentTask[] {
  return [...taskStore].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

export function createTask(input: {
  channel: Channel;
  recipient: string;
  action: string;
  payload: Record<string, unknown>;
  scheduledFor?: string;
}): AgentTask {
  const now = new Date().toISOString();
  const task: AgentTask = {
    taskId: `tsk_${Math.random().toString(36).slice(2, 10)}`,
    channel: input.channel,
    recipient: input.recipient,
    action: input.action,
    payload: input.payload,
    status: "pending",
    scheduledFor: input.scheduledFor ?? now,
    createdAt: now,
  };
  taskStore.unshift(task);
  return task;
}
