import { expect, test, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, expectNoHorizontalOverflow, login, shot } from './helpers'

/**
 * Mobile Ansicht (Pixel 7): alle sechs Schritte des im Desktop-Ablauf erzeugten Projekts über die
 * einklappbaren Bereiche bedienen, Überlauf prüfen, hellen Modus prüfen und das Projekt
 * zum Schluss samt abgeleiteter Dateien löschen.
 */
test.describe.configure({ mode: 'serial' })

let page: Page
let projectId = ''

const STEPS = [
  { n: 1, title: 'Quellen', probe: 'source-card' },
  { n: 2, title: 'Transkript', probe: 'segment' },
  { n: 3, title: 'Sprecher & Hörproben', probe: 'speaker-card' },
  { n: 4, title: 'Stimmenstudio', probe: 'role-voice-card' },
  { n: 5, title: 'Skript', probe: 'script-block' },
  { n: 6, title: 'Produktion', probe: 'production-card' },
] as const

test.beforeAll(async ({ browser }) => {
  // Übernimmt die Geräteeinstellungen des Projekts „mobil“ (siehe playwright.config.ts)
  page = await browser.newPage()
})

test.afterAll(async () => {
  await page?.close()
})

test('Projektübersicht auf dem Telefon', async () => {
  await login(page)
  const card = page.getByRole('article', { name: `Projekt ${PROJECT_TITLE}` })
  await expect(card).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-00-projekte')
  await card.getByRole('button', { name: `Weiterarbeiten an ${PROJECT_TITLE}` }).click()
  await expect(page).toHaveURL(/\/projekte\/[^/]+\/schritt\/\d$/)
  projectId = /\/projekte\/([^/]+)/.exec(page.url())![1]
})

for (const step of STEPS) {
  test(`Schritt ${step.n} (${step.title}) mobil bedienbar`, async () => {
    // Schrittleiste ist eingeklappt und öffnet sich als Schublade
    await expect(page.getByTestId('open-steps')).toBeVisible()
    await page.getByTestId('open-steps').click()
    const drawer = page.getByTestId('steps-drawer')
    await expect(drawer).toBeVisible()
    await drawer.getByTestId(`step-link-${step.n}`).click()
    await expect(drawer).toBeHidden()
    await expect(page).toHaveURL(new RegExp(`/schritt/${step.n}$`))
    await expect(page.getByRole('heading', { level: 1, name: step.title })).toBeVisible()
    await expect(page.getByTestId(step.probe).first()).toBeVisible()
    await expectNoHorizontalOverflow(page)
    await shot(page, `mobil-0${step.n}-${step.title.split(' ')[0].toLowerCase()}`)
  })
}

test('Werkzeuge, Player und Transkriptsuche mobil', async () => {
  // Werkzeugbereich (Aufträge) als Schublade
  await page.getByTestId('open-tools').click()
  const tools = page.getByTestId('tools-drawer')
  await expect(tools.getByTestId('job-list')).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await tools.getByRole('button', { name: 'Schließen' }).click()
  await expect(tools).toBeHidden()

  // Export im Player abspielen (Schritt 6 ist geöffnet)
  const m4b = page.locator('[data-testid="export-row"][data-kind="m4b"]').first()
  await m4b.getByRole('button', { name: /abspielen$/ }).click()
  await expect(page.getByTestId('player-title')).toContainText(/Hörbuch|M4B|Sandvik/)
  await expect(page.getByTestId('player-toggle')).toBeVisible()
  await expectNoHorizontalOverflow(page)

  // Transkriptsuche auf kleinem Bildschirm
  await page.getByTestId('open-steps').click()
  await page.getByTestId('steps-drawer').getByTestId('step-link-2').click()
  await page.getByLabel('In allen Transkripten suchen').fill('Leuchtturm')
  await expect(page.getByTestId('search-results').getByRole('button').first()).toBeVisible()
  await expectNoHorizontalOverflow(page)
})

test('Heller Modus mobil', async () => {
  const html = page.locator('html')
  const dark = (await html.getAttribute('class'))?.includes('dark')
  await page.getByTestId('theme-toggle').click()
  if (dark) await expect(html).not.toHaveClass(/dark/)
  else await expect(html).toHaveClass(/dark/)
  await page.waitForTimeout(400) // Farbübergänge abwarten
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-07-farbmodus')
  await page.getByTestId('theme-toggle').click()
})

test('Projekt samt abgeleiteter Stimmdateien löschen', async () => {
  const api = new Api(page)
  const before = await api.get<{ voices: Array<{ id: string }> }>(`/api/projects/${projectId}/voices`)
  expect(before.voices.length).toBeGreaterThan(0)

  await page.goto('/projekte')
  await page.getByRole('button', { name: `Aktionen für ${PROJECT_TITLE}` }).click()
  await page.getByRole('menuitem', { name: 'Projekt löschen …' }).click()
  const dialog = page.getByTestId('delete-project-dialog')
  await expect(dialog).toContainText('abgeleiteten Stimmdateien')
  await dialog.getByRole('button', { name: 'Endgültig löschen' }).click()
  await expect(page.getByText('Projekt gelöscht', { exact: true })).toBeVisible()
  await expect(page.getByRole('article', { name: `Projekt ${PROJECT_TITLE}` })).toHaveCount(0)

  const gone = await page.request.get(`/api/projects/${projectId}`)
  expect(gone.status()).toBe(404)
  for (const v of before.voices) {
    const r = await page.request.get(`/api/voices/${v.id}`)
    expect([404, 405]).toContain(r.status())
  }
})
