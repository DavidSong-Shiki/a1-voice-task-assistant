import {defineConfig} from 'vite';

export default defineConfig(({mode}) => ({
  // Production workbench assets use the single /app/ entrypoint.
  base: mode === 'demo' ? './' : '/app/',
  build: {rollupOptions: {input: mode === 'demo' ? 'demo.html' : 'index.html'}},
}));
