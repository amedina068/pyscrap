import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The dev server sends the API calls to `pyscrap serve`. changeOrigin stays false, so the
// browser Origin header gets to the CSRF check with no change.
const api = { target: 'http://127.0.0.1:8080', changeOrigin: false }

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: '../src/pyscrap/static',
    emptyOutDir: true,
    // The server sends the CSP default-src 'self'. Thus the build must not have
    // inline scripts or data: URLs.
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
  },
  server: { proxy: { '/admin/api': api, '/api': api, '/health': api } },
  // globals lets Testing Library unmount the components after each test.
  test: { environment: 'jsdom', globals: true, setupFiles: ['src/setupTests.ts'] },
})
