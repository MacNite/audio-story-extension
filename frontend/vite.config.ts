/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Ziel der API für Entwicklung und Vorschau (nginx liefert in Produktion alles same-origin aus).
const apiTarget = process.env.HOERWERK_API ?? 'http://127.0.0.1:8000'

const proxy = {
  '/api': {
    target: apiTarget,
    changeOrigin: false,
    ws: false,
    // Server-Sent Events dürfen nicht gepuffert oder komprimiert werden.
    configure: (p: { on: (ev: 'proxyRes', cb: (res: { headers: Record<string, unknown> }) => void) => void }) => {
      p.on('proxyRes', (res) => {
        const type = String(res.headers['content-type'] ?? '')
        if (type.includes('text/event-stream')) {
          res.headers['cache-control'] = 'no-cache, no-transform'
          res.headers['x-accel-buffering'] = 'no'
          delete res.headers['content-length']
        }
      })
    },
  },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: process.env.HOERWERK_DEV_HOST ?? '127.0.0.1',
    port: Number(process.env.HOERWERK_DEV_PORT ?? 5173),
    strictPort: true,
    proxy,
  },
  preview: {
    host: process.env.HOERWERK_DEV_HOST ?? '127.0.0.1',
    port: Number(process.env.HOERWERK_PREVIEW_PORT ?? 4173),
    strictPort: true,
    proxy,
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    target: 'es2022',
    chunkSizeWarningLimit: 900,
  },
  test: {
    environment: 'jsdom',
    globals: false,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
    restoreMocks: true,
  },
})
