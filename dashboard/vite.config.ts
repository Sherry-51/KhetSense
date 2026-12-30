import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Built assets go straight into the FastAPI static folder so one local server
// (http://<laptop-ip>:8000) serves both the API and the dashboard.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: fileURLToPath(new URL('../backend/app/static', import.meta.url)),
    emptyOutDir: true,
  },
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
})
