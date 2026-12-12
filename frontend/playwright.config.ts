import { defineConfig } from '@playwright/test'

const port = Number(process.env.VERICLAIM_TEST_PORT ?? 4184)
const baseURL = `http://127.0.0.1:${port}`
const channel = process.env.VERICLAIM_BROWSER_CHANNEL

export default defineConfig({
  testDir: './tests',
  timeout: 45_000,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL,
    channel,
    acceptDownloads: true,
    viewport: { width: 1440, height: 1000 },
    trace: 'retain-on-failure',
  },
  webServer: {
    command: `npm run dev -- --port ${port} --strictPort`,
    url: baseURL,
    timeout: 90_000,
    reuseExistingServer: false,
    env: {
      VITE_SUPABASE_URL: '',
      VITE_SUPABASE_PUBLISHABLE_KEY: '',
      VITE_SUPABASE_ANON_KEY: '',
    },
  },
})
