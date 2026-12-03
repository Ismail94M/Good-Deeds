/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In Docker the API is reachable at http://api:8000; locally at http://localhost:8000.
const apiTarget = process.env.VITE_API_PROXY_TARGET ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Dev only: lets a phone reach the dev server through a temporary
    // `cloudflared tunnel` HTTPS link (camera and location need HTTPS).
    allowedHosts: ['.trycloudflare.com'],
    // Docker on Windows doesn't forward file-change events into the container,
    // so the dev server polls when VITE_USE_POLLING is set (docker-compose sets it).
    watch: process.env.VITE_USE_POLLING ? { usePolling: true, interval: 300 } : undefined,
    proxy: {
      // xfwd: send X-Forwarded-For, so per-IP limits see the visitor, not the proxy
      // (SEC6C-M2; the API trusts it only from GD_TRUSTED_PROXIES).
      '/api': { target: apiTarget, changeOrigin: true, xfwd: true },
      // M6C D128: the API serves the public share page `/s/{code}` and `/s/{code}/card.png`
      // (no rewrite). A regex key, so `/settings`, `/scan/...` and other app routes stay here.
      '^/s/': { target: apiTarget, changeOrigin: true, xfwd: true },
      // SEO (docs/SEO-DESIGN.md): the API server-renders the public impact page, and serves
      // robots.txt and sitemap.xml at the root (reached through the web origin like `/s/`).
      '^/impact/': { target: apiTarget, changeOrigin: true, xfwd: true },
      '/robots.txt': { target: apiTarget, changeOrigin: true, xfwd: true },
      '/sitemap.xml': { target: apiTarget, changeOrigin: true, xfwd: true },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
  },
})
