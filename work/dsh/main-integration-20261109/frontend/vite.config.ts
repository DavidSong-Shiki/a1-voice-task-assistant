import {defineConfig} from 'vite';

export default defineConfig(({mode}) => ({
  // Both production entrypoints share assets mounted under /leader/.
  base: mode === 'demo' ? './' : '/leader/',
  build: {rollupOptions: {input: mode === 'demo' ? 'demo.html' : 'index.html'}},
}));
