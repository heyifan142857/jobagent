import { defineConfig } from 'vitest/config';

export default defineConfig({
  resolve: {
    alias: {
      '@': new URL('./src', import.meta.url).pathname,
    },
  },
  test: {
    env: {
      VITE_API_BASE_URL: '',
    },
    environment: 'jsdom',
    setupFiles: './src/setupTests.ts',
    globals: true,
  },
});
