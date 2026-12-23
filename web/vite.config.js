import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` passes data requests on to a running stack
const site = "http://127.0.0.1:" + (process.env.WEB_PORT || 8080);

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": site, "/ws": { target: site, ws: true } } },
});
