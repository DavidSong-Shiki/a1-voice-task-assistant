import { defineConfig } from 'vite';

export default defineConfig({
  base: '/admin/',
  server: { host: '127.0.0.1', port: 5200, strictPort: true },
  build: { outDir: 'dist' },
});
