import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// `npm run dev` serves the HUD on :5173 and forwards the API and WebSocket to a running
// `python main.py --no-window` on :7400. `npm run build` writes hud/dist, which Python serves.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:7400',
      '/ws': { target: 'ws://127.0.0.1:7400', ws: true },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true, chunkSizeWarningLimit: 1200 },
});
