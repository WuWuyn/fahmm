import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

// Build the browser preview independently of the Tauri desktop application.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist-web-preview",
    emptyOutDir: true,
    rollupOptions: { input: path.resolve(import.meta.dirname, "web-preview.html") },
  },
});
