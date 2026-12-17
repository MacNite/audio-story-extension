import { defineConfig, devices } from '@playwright/test'

/**
 * Oberflächentests gegen einen laufenden Hörwerk-Stack im Testmodus
 * (CI: Compose-Teststack über nginx; lokal: scripts/dev-local.sh + `npx vite preview`).
 *
 *   E2E_BASE_URL   Adresse der Weboberfläche (Standard http://127.0.0.1:4173)
 *   E2E_USER       Benutzername (Standard admin)
 *   E2E_PASSWORD   Passwort (Pflicht)
 *   E2E_AUDIO_DIR  Ordner mit den synthetischen Testquellen (scripts/make_test_audio.py)
 */
const baseURL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:4173'
const executablePath = process.env.PW_CHROMIUM_PATH || undefined

export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results',
  // Die Abläufe bauen aufeinander auf und teilen sich einen Server mit einem Schwerlast-Auftrag zur Zeit.
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 6 * 60_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }]],
  use: {
    baseURL,
    locale: 'de-DE',
    timezoneId: 'Europe/Berlin',
    trace: 'off',
    screenshot: 'only-on-failure',
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
    launchOptions: executablePath ? { executablePath } : undefined,
  },
  projects: [
    {
      name: 'desktop',
      testMatch: /.*\.desktop\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'mobil',
      testMatch: /.*\.mobil\.spec\.ts/,
      // nutzt das im Desktop-Ablauf erzeugte Projekt
      dependencies: ['desktop'],
      use: { ...devices['Pixel 7'] },
    },
  ],
})
