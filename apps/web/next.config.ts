import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // Dev access logs include raw request paths and query strings.
  logging: { incomingRequests: false, fetches: { fullUrl: false } },
};

export default config;
