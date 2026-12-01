import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` proxies the API to a core started by hand on port 8765 (python -m addmixer --port 8765).
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: { proxy: { "/api": { target: "http://127.0.0.1:8765", ws: true } } },
});
