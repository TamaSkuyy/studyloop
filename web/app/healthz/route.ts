/**
 * Lightweight liveness endpoint for the Compose healthcheck and reverse
 * proxies. It answers from the Next.js process without touching the API or
 * reading the session, so a health probe does not fan out into
 * `/api/auth/session` every five seconds and pollute the M3 observability
 * ledger or the API rate-limit bucket. It is intentionally excluded from the
 * proxy matcher and exposes no data.
 */

export const dynamic = "force-dynamic";

export function GET(): Response {
  return new Response("ok\n", {
    status: 200,
    headers: {
      "cache-control": "no-store",
      "content-type": "text/plain; charset=utf-8",
    },
  });
}
