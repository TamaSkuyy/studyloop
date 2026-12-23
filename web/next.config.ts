import type { NextConfig } from "next";

/**
 * M3 security headers. Applied to every route (pages, server actions, assets
 * that Next serves). Deliberately no Content-Security-Policy here: the App
 * Router emits inline bootstrap scripts and a strict policy needs per-request
 * nonces, which is out of scope for the single-user local stack; see
 * docs/DESIGN.md "M3 limitations". No HSTS either, because the default stack
 * serves plain HTTP on 127.0.0.1.
 */
const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  {
    key: "Permissions-Policy",
    value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
  },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
  { key: "X-DNS-Prefetch-Control", value: "off" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async headers() {
    return [
      {
        // Every route, including server actions and API rewrites handled here.
        source: "/:path*",
        headers: securityHeaders,
      },
    ];
  },
};

export default nextConfig;
