import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests/browser',
  use: {
    baseURL: process.env.TEST_ORIGIN ?? 'http://127.0.0.1:5186',
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  },
})
