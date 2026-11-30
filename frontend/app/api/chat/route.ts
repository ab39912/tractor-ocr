// Streams the answer from FastAPI to the browser without buffering it.
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60; // seconds: long answers stream for a while (Vercel function limit)

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:8000";

export async function POST(req: Request) {
  const body = await req.text();
  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND_URL}/api/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        // the visitor's address, for the backend's per-visitor rate limit
        "X-Client-IP": (req.headers.get("x-forwarded-for") || "").split(",")[0].trim() || "unknown",
      },
      body,
      signal: req.signal, // user pressed Stop -> cancel the backend request too
    });
  } catch {
    return Response.json(
      { error: "The answer service isn't reachable right now. If it was asleep it is starting up: please try again in a minute." },
      { status: 502 },
    );
  }
  if (upstream.status === 429) {
    // rate limit: pass the backend's friendly message through unchanged
    return new Response(upstream.body, { status: 429, headers: { "Content-Type": "application/json" } });
  }
  if (!upstream.ok || !upstream.body) {
    return Response.json({ error: `Backend error ${upstream.status}: ${await upstream.text()}` }, { status: 502 });
  }
  return new Response(upstream.body, {
    headers: {
      "Content-Type": "application/x-ndjson; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    },
  });
}
