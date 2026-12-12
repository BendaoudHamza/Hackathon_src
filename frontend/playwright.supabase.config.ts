import { defineConfig } from '@playwright/test'
import base from './playwright.config'

export default defineConfig({
  ...base,
  testMatch: 'ocr-workflow.live.ts',
  timeout: 180_000,
  use: { ...base.use, trace: 'off', screenshot: 'off', video: 'off' },
  webServer: { ...base.webServer!, env: { VERICLAIM_SKIP_OCR: '1' } },
})
