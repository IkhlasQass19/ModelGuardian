import { upstream } from "@/lib/upstream";

export async function POST(request: Request, context: { params: Promise<{ id: string; action: string }> }) {
  const { id, action } = await context.params;
  if (!["approve", "reject", "promote", "rollback"].includes(action) || !/^[a-zA-Z0-9_-]{1,128}$/.test(id)) {
    return Response.json({ detail: "Unknown case action." }, { status: 404 });
  }
  // A browser must present a freshly supplied bearer. No cookies or server-side admin credentials are forwarded.
  const token = request.headers.get("authorization") ?? "";
  if (!/^Bearer [^\s]{1,4096}$/.test(token)) {
    return Response.json({ detail: "An operator credential is required." }, { status: 401 });
  }
  if (!request.headers.get("content-type")?.toLowerCase().startsWith("application/json")) {
    return Response.json({ detail: "Send a JSON decision." }, { status: 415 });
  }
  if (request.headers.get("sec-fetch-site") === "cross-site") {
    return Response.json({ detail: "Use the dashboard to submit a decision." }, { status: 403 });
  }
  const body = await request.json().catch(() => null);
  const reason = typeof body?.reason === "string" ? body.reason.trim() : "";
  if (reason.length < 3 || reason.length > 500) {
    return Response.json({ detail: "Enter a reason of 3 to 500 characters." }, { status: 400 });
  }
  return upstream(`/v1/cases/${id}/${action}`, {
    method: "POST", headers: { Authorization: token, "Content-Type": "application/json" },
    body: JSON.stringify({ reason })
  });
}
