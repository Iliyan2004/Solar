import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The backend runs on 8011; override with SOLARGEOAI_API.
const api = process.env.SOLARGEOAI_API ?? "http://127.0.0.1:8011";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: api, changeOrigin: true } } },
  test: { environment: "jsdom", globals: true },
});
