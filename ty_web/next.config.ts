import type { NextConfig } from "next";

const nextConfig: NextConfig = {
    allowedDevOrigins: ["15-ai.net"],
    output: process.env.TY_WEB_STANDALONE === "1" ? "standalone" : undefined,
};

export default nextConfig;
