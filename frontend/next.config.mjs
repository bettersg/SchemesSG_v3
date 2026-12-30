import path from "node:path";
import { fileURLToPath } from "node:url";

const configDirectory = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  outputFileTracingRoot: configDirectory,

  experimental: {
    // Keep `inlineCss` off until https://github.com/vercel/next.js/issues/95141
    // is fixed. It paints about 0.6s sooner on a slow phone's first visit, but
    // writes the stylesheet into every page file up to eight times. The server
    // keeps the pages it refreshes in its 512 MiB of memory, so it ran out after
    // about 60 of them and sent pages cut off half way.
    swcPlugins: [["@lingui/swc-plugin", {}]],
  },

  // CSP is deliberately omitted: it needs a nonce strategy for Next's inline
  // scripts and would break the app if added blind.
  // /catalog/all was the unfiltered view before /catalog became it. Permanent,
  // so any inbound link or indexed copy consolidates onto the canonical URL.
  async redirects() {
    return [
      { source: "/catalog/all", destination: "/catalog", permanent: true },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          {
            key: "Referrer-Policy",
            value: "strict-origin-when-cross-origin",
          },
        ],
      },
    ];
  },

  env: {
    APP_ENV: process.env.APP_ENV || "development",
  },
  images: {
    remotePatterns: [
      {
        hostname: "schemes.sg",
      },
    ],
  },
};

export default nextConfig;
