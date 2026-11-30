/**
 * Configure the standalone administration center build and local Vite server.
 * The React entry is served beneath /admin/ and built into dist for staging.
 * Keep local development bound to loopback and preserve the deployed asset base.
 */
import { defineConfig } from 'vite';

export default defineConfig({
  base: '/admin/',
  server: { host: '127.0.0.1', port: 5200, strictPort: true },
  build: { outDir: 'dist' },
});
