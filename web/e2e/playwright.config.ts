// The browser smoke test. Run it with `make smoke`, which is not part of `make check`.
import { defineConfig, type PlaywrightTestOptions } from '@playwright/test'

const IPAD = { width: 1180, height: 820 }
const PHONE = { width: 390, height: 844 }

const device = (browserName: 'chromium' | 'webkit', viewport: typeof IPAD) => ({
  name: `${browserName} ${viewport.width}x${viewport.height}`,
  use: {
    browserName,
    viewport,
    hasTouch: true,
    isMobile: true,
    deviceScaleFactor: 2,
  } satisfies Partial<PlaywrightTestOptions> & { browserName: string },
})

export default defineConfig({
  testDir: '.',
  outputDir: '../../build/smoke',
  forbidOnly: !!process.env.CI,
  // A second try would hide what is wrong with the first.
  retries: 0,
  workers: 2,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: { actionTimeout: 10_000, trace: 'retain-on-failure' },
  projects: [
    device('chromium', IPAD),
    device('chromium', PHONE),
    device('webkit', IPAD),
    device('webkit', PHONE),
  ],
})
