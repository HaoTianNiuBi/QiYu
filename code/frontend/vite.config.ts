import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        // Stable runtime dependencies can be reused when an individual screen changes.
        manualChunks(id) {
          const module = id.replaceAll("\\", "/");
          if (/\/node_modules\/(react|react-dom|scheduler)\//.test(module)) return "react-runtime";
          if (/\/node_modules\/(gsap|@gsap)\//.test(module)) return "scene-motion";
          if (/\/node_modules\/@ant-design\/(cssinjs|cssinjs-utils|colors|fast-color)\//.test(module)) return "ui-theme";
        },
      },
    },
  },
  resolve: { dedupe: ["react", "react-dom"] },
  server: { proxy: { "/api": { target: "http://127.0.0.1:8765", timeout: 210000, proxyTimeout: 210000 } } },
});
