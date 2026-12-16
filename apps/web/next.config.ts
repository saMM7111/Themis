import type { NextConfig } from "next";

const config: NextConfig = { output: "standalone", turbopack: { root: __dirname } };

export default config;
