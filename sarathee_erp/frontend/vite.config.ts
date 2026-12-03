import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig(({ command }) => ({
  plugins: [vue()],
  base: command === "build" ? "/assets/sarathee_erp/frontend/" : "/",
  build: {
    outDir: "../sarathee_erp/public/frontend",
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        entryFileNames: "staff.js",
        chunkFileNames: "chunks/[name].js",
        assetFileNames: (info) => {
          const name = info.name || "";
          if (name.endsWith(".css")) return "staff.css";
          return "files/[name][extname]";
        },
      },
    },
  },
  server: {
    port: 8081,
    proxy: {
      "/api": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/assets": { target: "http://127.0.0.1:8080", changeOrigin: true },
    },
  },
}));
