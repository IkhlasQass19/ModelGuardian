// All allowed upstream paths are supplied by server-side route handlers.
export async function upstream(path: string, init?: RequestInit): Promise<Response> {
  try {
    const origin = process.env.GUARDIAN_API_URL ?? "http://127.0.0.1:8000";
    const response = await fetch(new URL(path, origin), {
      ...init, redirect: "error", cache: "no-store", signal: AbortSignal.timeout(20000)
    });
    return new Response(response.body, {
      status: response.status,
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store" }
    });
  } catch {
    return Response.json({ detail: "The reliability API could not be reached." }, {
      status: 502, headers: { "Cache-Control": "no-store" }
    });
  }
}
