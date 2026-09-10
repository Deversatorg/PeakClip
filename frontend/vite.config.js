import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://localhost:8420',
        changeOrigin: true,
      },
      '/files': {
        target: 'http://localhost:8420',
        changeOrigin: true,
      },
      '/demo': {
        target: 'http://localhost:8420',
        changeOrigin: true,
      }
    }
  }
})
