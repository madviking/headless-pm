import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Preserve the configured loopback origin when redirecting to the scoped dashboard.
  skipMiddlewareUrlNormalize: true,
};

export default nextConfig;
