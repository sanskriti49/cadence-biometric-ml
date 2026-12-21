import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const localhostOriginRedirect = {
  name: "cadence-localhost-origin-redirect",
  configureServer(server) {
    server.middlewares.use((req, res, next) => {
      const host = req.headers.host || "";
      if (host.startsWith("127.0.0.1:") && !req.url?.startsWith("/api/")) {
        const port = host.slice("127.0.0.1:".length);
        res.statusCode = 302;
        res.setHeader("Location", `http://localhost:${port}${req.url || "/"}`);
        res.end();
        return;
      }
      next();
    });
  },
};

export default defineConfig({
  plugins: [react(), localhostOriginRedirect],
  build: {
    outDir: "dist",
  },
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8019",
        changeOrigin: true,
      },
    },
  },
});
