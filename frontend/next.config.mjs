/** @type {import('next').NextConfig} */
const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:8000";

const nextConfig = {
  // The browser only ever talks to this Next.js server. Requests to /backend/* are proxied to
  // the FastAPI server, so there is no CORS setup and no second Codespaces port to authorize.
  // (The streaming chat endpoint has its own route handler: app/api/chat/route.ts.)
  async rewrites() {
    return [{ source: "/backend/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
  // Codespaces serves the dev server from https://<name>-3000.app.github.dev
  allowedDevOrigins: ["*.app.github.dev", "*.github.dev"],
};

export default nextConfig;
