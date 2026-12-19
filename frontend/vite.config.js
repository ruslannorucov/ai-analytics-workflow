import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The browser talks only to the Vite dev server. Requests to /api are forwarded
// to FastAPI, so both look like one origin and the backend needs no CORS setup.
// Override the backend address with API_TARGET (e.g. when it runs on another port).
const apiTarget = process.env.API_TARGET ?? 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  preview: {
    proxy: {
      '/api': { target: apiTarget, changeOrigin: true, rewrite: (path) => path.replace(/^\/api/, '') },
    },
  },
  test: {
    environment: 'node',
  },
});
