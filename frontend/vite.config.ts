/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// What the login and gate screens download before the panel: the entry chunk (React, the query
// library, the login screen). The panel and its heavy pages are chunks loaded after the login
// (App.tsx, routes.tsx), so this stays small, and a view that is imported from the entry by mistake
// fails the build here instead of quietly bringing the whole panel back (it was one 900 kB file).
const ENTRY_BUDGET_BYTES = 340_000;

function entryBudget(): Plugin {
  return {
    name: "entry-budget",
    generateBundle(_options, bundle) {
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== "chunk" || !chunk.isEntry) continue;
        const bytes = new TextEncoder().encode(chunk.code).length;
        if (bytes > ENTRY_BUDGET_BYTES) {
          this.error(
            `The entry chunk ${chunk.fileName} is ${bytes} bytes, over the budget of ${ENTRY_BUDGET_BYTES}: ` +
              "something the login screen imports reaches the panel (import the panel's code through " +
              "App.tsx's lazy PanelApp only; see vite.config.ts).",
          );
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), entryBudget()],
  server: {
    // In development Vite serves the panel and forwards API calls to the
    // backend (`uv run uvicorn --factory beacon.main:create_app --reload`).
    proxy: { "/api": "http://localhost:8000" },
  },
  test: {
    environment: "jsdom",
    globals: true,
    // Vitest replaces a stylesheet by an empty one unless told otherwise; tokens.test.ts reads
    // the real text of every .css file.
    css: { include: [/\.css\?raw$/] },
    setupFiles: ["./src/test/setup.ts"],
    // Measured only when asked (`npm test -- --coverage`, as CI does): lcov for SonarQube.
    coverage: {
      provider: "v8",
      reporter: ["lcov", "text-summary"],
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/api/schema.d.ts"],
    },
  },
});
