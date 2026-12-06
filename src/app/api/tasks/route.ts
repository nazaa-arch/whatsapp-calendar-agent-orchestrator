import { NextResponse } from "next/server";
import { createTask, listTasks, type Channel } from "@/lib/orchestrator";

const VALID_CHANNELS: Channel[] = ["whatsapp", "email", "calendar"];

export async function GET() {
  return NextResponse.json({ tasks: listTasks() });
}

export async function POST(request: Request) {
  const body = await request.json();
  const channel = body?.channel as Channel;
  if (!VALID_CHANNELS.includes(channel)) {
    return NextResponse.json({ error: "Invalid channel" }, { status: 400 });
  }
  if (!body?.recipient || !body?.action) {
    return NextResponse.json({ error: "recipient and action are required" }, { status: 400 });
  }
  const task = createTask({
    channel,
    recipient: String(body.recipient),
    action: String(body.action),
    payload: typeof body.payload === "object" && body.payload !== null ? body.payload : {},
    scheduledFor: body.scheduledFor ? String(body.scheduledFor) : undefined,
  });
  return NextResponse.json({ task }, { status: 201 });
}
