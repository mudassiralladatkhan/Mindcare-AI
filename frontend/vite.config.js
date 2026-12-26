import { defineConfig } from 'vite';

// The page only uses relative addresses such as /api/chat. These rules pass them on to the right service, the same way
// nginx does in Docker. The first match wins, so the dashboard has to come first.
const proxy = {
  '/api/dashboard': 'http://127.0.0.1:8006',
  '/api': 'http://127.0.0.1:8001',
};

// 127.0.0.1 keeps the page private to this computer.
export default defineConfig({
  server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, proxy },
});
