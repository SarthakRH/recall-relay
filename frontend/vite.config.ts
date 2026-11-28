import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// One browser origin in development: proxy backend routes to Django (master guide §5.5).
const backend = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': backend,
      '/accounts': backend,
      '/admin': backend,
    },
  },
})
