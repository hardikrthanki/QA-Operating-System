import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // Allows the temporary Cloudflare tunnel hostname (link access).
    allowedHosts: ['.trycloudflare.com'],
    // Remote (link) visitors call the gateway through this same site.
    proxy: {
      '/gateway': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: path => path.replace(/^\/gateway/, ''),
      },
    },
  },
})
