import { defineConfig } from 'vitest/config'

export default defineConfig({
  oxc: { jsx: { runtime: 'automatic', importSource: 'preact' } },
  // The content security policy allows only the app's own origin, so nothing is inlined as data:.
  build: { assetsInlineLimit: 0 },
  server: { proxy: { '/api': 'http://127.0.0.1:8080' } },
  test: {
    environment: 'jsdom',
    include: ['{src,lab,tooling}/**/*.test.{ts,tsx}'],
    setupFiles: ['src/testSetup.ts'],
    // Node has its own localStorage, which would get in the way of the one in jsdom.
    execArgv: ['--no-experimental-webstorage'],
  },
})
