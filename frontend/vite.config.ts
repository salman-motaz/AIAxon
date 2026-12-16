import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    // "@/..." means "src/..." (shadcn components import this way)
    alias: { '@': path.resolve(import.meta.dirname, 'src') },
  },
  server: {
    // Inside Docker on macOS, file-change events do not reach the container,
    // so Vite checks the files itself. Without this, hot reload does not work.
    watch: { usePolling: true },
    // The browser talks only to Vite. Calls to /api/... are forwarded to the API
    // container ("api" is its docker compose service name), with "/api" removed:
    // /api/stores -> http://api:8000/stores. This avoids CORS problems.
    proxy: {
      '/api': {
        target: 'http://api:8000',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
})
