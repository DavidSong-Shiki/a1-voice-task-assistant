/**
 * Configures Vite entrypoints and asset bases for the formal workbench and local demo.
 * Normal builds serve index.html under /app/; demo mode uses demo.html and relative assets.
 * Keep the production asset base aligned with the backend workbench mount.
 */
import {defineConfig} from 'vite';

export default defineConfig(/** Select the demo or formal entrypoint and matching asset base from the Vite mode. */ ({mode}) => ({
  // Production workbench assets use the single /app/ entrypoint.
  base: mode === 'demo' ? './' : '/app/',
  build: {rollupOptions: {input: mode === 'demo' ? 'demo.html' : 'index.html'}},
}));
