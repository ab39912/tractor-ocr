// Streams the answer from FastAPI to the browser without buffering it.
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:8000";

export async function POST(req: Request) {
  const body = await req.text();
  let upstream: Response;
  try {
    upstream = await fetch(`${BACKEND_URL}/api/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      signal: req.signal, // user pressed Stop -> cancel the backend request too
    });
  } catch {
    return Response.json(
      { error: "The answer service isn't running. Start it with ./dev.sh (or: cd backend && uvicorn api:app --port 8000)." },
      { status: 502 },
    );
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
