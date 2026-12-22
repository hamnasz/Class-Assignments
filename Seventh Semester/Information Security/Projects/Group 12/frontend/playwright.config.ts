import { defineConfig } from '@playwright/test'

/** Uses the installed Google Chrome. Set PW_CHANNEL=msedge to use Microsoft Edge instead. */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  workers: '50%',
  timeout: 30_000,
  outputDir: './.playwright',
  reporter: [['list'], ['json', { outputFile: '../test_results/raw/playwright.json' }]],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    channel: process.env.PW_CHANNEL ?? 'chrome',
    viewport: { width: 1440, height: 900 },
    permissions: ['clipboard-read', 'clipboard-write'],
  },
  webServer: [
    { command: '.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000', cwd: '../backend', url: 'http://127.0.0.1:8000/api/health', reuseExistingServer: true },
    { command: 'npm run dev', url: 'http://127.0.0.1:5173', reuseExistingServer: true },
  ],
})
