import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  server: {
    proxy: { '/api': { target: process.env.API_TARGET || 'http://127.0.0.1:18000', changeOrigin: true } },
  },
  plugins: [react(), tailwindcss()],
})
