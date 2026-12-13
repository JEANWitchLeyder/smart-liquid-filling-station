import {defineConfig} from 'vite';

export default defineConfig({
  server: {
    strictPort: true,
    proxy: {'/api': process.env.FILLING_DEV_API || 'http://127.0.0.1:18080'},
  },
});
