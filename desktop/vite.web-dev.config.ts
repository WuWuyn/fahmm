import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import process from "node:process";

const apiPort = process.env.FAHMM_WEB_API_PORT || "1427";
if (!/^\d{1,5}$/.test(apiPort) || Number(apiPort) < 1024 || Number(apiPort) > 65535) {
  throw new Error("Invalid local API port");
}

// Local prototype only; this proxy is not a production deployment setup.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 1428,
    strictPort: true,
    proxy: { "/api": `http://127.0.0.1:${apiPort}` },
  },
});
