import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Backend-Adresse aus frontend/.env.local (BACKEND_URL=...), Standard: Port 8000
  const env = loadEnv(mode, process.cwd(), '')
  const backend = env.BACKEND_URL || 'http://localhost:8000'

  return {
    plugins: [react()],
    server: {
      // /api/... an das FastAPI-Backend weiterleiten: Der Browser spricht nur mit Port 5173,
      // daher kein CORS-Problem und bei SSH/VS-Code-Remote nur eine Portweiterleitung nötig.
      proxy: {
        '/api': backend,
      },
    },
  }
})
