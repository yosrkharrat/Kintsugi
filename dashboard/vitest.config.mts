import { defineConfig } from "vitest/config";

// Unit tests for the pure helpers in lib/: what a run's record means for the
// page. No browser and no server; `pnpm test` runs them once and exits.
export default defineConfig({
  resolve: { alias: { "@": import.meta.dirname } },
  test: { environment: "node", include: ["lib/**/*.test.ts"] },
});
