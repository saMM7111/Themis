import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  use: { baseURL: process.env.THEMIS_E2E_BASE_URL, actionTimeout: 10_000 },
});
