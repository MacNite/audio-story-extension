import { expect, test, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, expectNoHorizontalOverflow, login, shot } from './helpers'

/**
 * Mobile Ansicht (Pixel 7): alle sieben Schritte des im Desktop-Ablauf erzeugten Projekts über die
 * einklappbaren Bereiche bedienen, Überlauf prüfen, hellen Modus prüfen und das Projekt
 * zum Schluss samt abgeleiteter Dateien löschen.
 */
test.describe.configure({ mode: 'serial' })

let page: Page
let projectId = ''

const STEPS = [
  { n: 1, key: 'quellen', title: 'Quellen', probe: 'source-card' },
  { n: 2, key: 'transkript', title: 'Transkript', probe: 'segment' },
  { n: 3, key: 'sprecher', title: 'Sprecher & Hörproben', probe: 'speaker-summary' },
  { n: 4, key: 'stimmen', title: 'Stimmenstudio', probe: 'role-voice-card' },
  { n: 5, key: 'skript', title: 'Skript', probe: 'script-block' },
  // Hörbuchprojekt: das optionale Soundstudio ist aus und bietet das Einschalten an
  { n: 6, key: 'soundstudio', title: 'Soundstudio', probe: 'sound-optional' },
  { n: 7, key: 'produktion', title: 'Produktion', probe: 'production-card' },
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
  await expect(page).toHaveURL(/\/projekte\/[^/]+\/schritt\/[a-z]+$/)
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
    await expect(page).toHaveURL(new RegExp(`/schritt/${step.key}$`))
    await expect(page.getByRole('heading', { level: 1, name: step.title })).toBeVisible()
    await expect(page.getByTestId(step.probe).first()).toBeVisible()
    await expectNoHorizontalOverflow(page)
    await shot(page, `mobil-0${step.n}-${step.title.split(' ')[0].toLowerCase()}`)
  })
}

test('Audioressourcen mobil: Bibliothek und Abspielreihenfolge ohne Überlauf', async () => {
  await page.goto(`/projekte/${projectId}/schritt/quellen`)
  await page.getByTestId('tab-resources').click()
  await expect(page.getByTestId('resource-card').first()).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-08-audioressourcen')
  await page.goto(`/projekte/${projectId}/schritt/produktion`)
  await page.getByTestId('cue-panel').scrollIntoViewIfNeeded()
  await expect(page.getByTestId('sequence-insert').first()).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await page.getByTestId('add-placement').first().click()
  await expect(page.getByTestId('placement-dialog')).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-09-platzieren')
  await page.getByTestId('placement-dialog').getByRole('button', { name: 'Abbrechen' }).click()
})

test('Werkzeuge, Player und Transkriptsuche mobil', async () => {
  // Werkzeugbereich (Aufträge) als Schublade
  await page.getByTestId('open-tools').click()
  const tools = page.getByTestId('tools-drawer')
  await expect(tools.getByTestId('job-list')).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await tools.getByRole('button', { name: 'Schließen' }).click()
  await expect(tools).toBeHidden()

  // Export im Player abspielen (Schritt 7 ist geöffnet)
  const m4b = page.locator('[data-testid="export-row"][data-kind="m4b"]').first()
  await m4b.getByRole('button', { name: /abspielen$/ }).click()
  await expect(page.getByTestId('player-title')).toContainText(/Hörbuch|M4B|Sandvik/)
  await expect(page.getByTestId('player-toggle')).toBeVisible()
  await expect(page.getByTestId('player-download')).toBeVisible()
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

test('Sprecherprüfung mobil: alle Ansichten ohne Querscrollen', async () => {
  await page.goto(`/projekte/${projectId}/schritt/sprecher`)
  for (const [tab, probe] of [
    ['tab-zeitleiste', 'speaker-timeline'],
    ['tab-besetzung', 'cast-overview'],
    ['tab-sprecher', 'speaker-card'],
  ]) {
    await page.getByTestId(tab).click()
    await expect(page.getByTestId(probe).first()).toBeVisible()
    await expectNoHorizontalOverflow(page)
    await shot(page, `mobil-03-${tab}`)
  }
})

test('Sprecherauswahl mit 20 Sprechern, Quellenart, Stimmgrundlage und Rollenvorgabe bei 360 px', async () => {
  const size = page.viewportSize()!
  await page.setViewportSize({ width: 360, height: 740 })
  // Viele Sprecher und lange Quellennamen nur in der Antwort ergänzen – der Server bleibt unverändert
  const url = `**/api/projects/${projectId}/speakers`
  await page.route(url, async (route) => {
    const r = await route.fetch()
    const body = (await r.json()) as { speakers: Array<Record<string, unknown>> }
    const first = body.speakers[0]
    for (let i = body.speakers.length; i < 20; i++) {
      body.speakers.push({ ...first, id: `zusatz-${i}`, name: `Zusatzstimme ${i}`, clips: [], source_name: `Eine_sehr_lange_Quellenbezeichnung_ohne_Leerzeichen_Teil_${i}_ungekürzt.mp3` })
    }
    await route.fulfill({ response: r, json: body })
  })
  await page.goto(`/projekte/${projectId}/schritt/sprecher`)
  const cards = page.getByTestId('role-card')
  await expect(cards.first()).toBeVisible()
  await expect(page.locator('[data-testid="speaker-picker-toggle"][aria-expanded="true"]')).toHaveCount(0)
  const card = cards.last()
  await card.getByTestId('speaker-picker-toggle').click()
  await expect(card.getByRole('checkbox')).toHaveCount(20)
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-03-sprecherauswahl')
  await card.getByRole('searchbox', { name: 'Sprecher suchen' }).fill('Teil_19')
  await expect(card.getByRole('checkbox')).toHaveCount(1)
  await card.getByRole('checkbox').click({ trial: true }) // erreichbar, nicht vom Player verdeckt
  await card.getByTestId('speaker-picker-toggle').click()
  await expect(card.getByRole('checkbox')).toHaveCount(0)
  await page.unroute(url)

  for (const [step, probe] of [
    ['quellen', 'source-mode'],
    ['stimmen', 'voice-basis'],
    ['skript', 'role-limit'],
  ]) {
    await page.goto(`/projekte/${projectId}/schritt/${step}`)
    await page.getByTestId(probe).first().scrollIntoViewIfNeeded()
    await expect(page.getByTestId(probe).first()).toBeVisible()
    await expectNoHorizontalOverflow(page)
    await shot(page, `mobil-10-${probe}`)
  }
  await page.setViewportSize(size)
})

test('Text-KI-Einrichtung mobil: Anbieter, Aufgaben als beschriftete Formulare', async () => {
  await page.goto('/einrichtung#ki-anbieter')
  await expect(page.getByTestId('textai-mode')).toBeVisible()
  await expect(page.getByTestId('provider-card').first()).toBeVisible()
  await expectNoHorizontalOverflow(page)
  await shot(page, 'mobil-08-ki-anbieter')

  await page.getByTestId('setup-tab-ki-aufgaben').click()
  await expect(page).toHaveURL(/#ki-aufgaben$/)
  // Mobil keine Tabelle, sondern beschriftete Formulare: globaler Standard plus acht Aufgaben
  await expect(page.getByTestId('task-table')).toHaveCount(0)
  for (const t of ['suggest_roles', 'voice_briefs', 'chapter_notes', 'series_bible', 'outline', 'scenes', 'rewrite_scene', 'sound_design']) {
    await expect(page.locator(`section[data-testid="task-row"][data-task="${t}"]`)).toHaveCount(1)
  }
  await expect(page.locator('section[data-testid="task-row"][data-task="outline"]').getByLabel('Verbindung')).toBeVisible()
  await expectNoHorizontalOverflow(page)

  await page.getByTestId('setup-tab-ki-verbrauch').click()
  await expect(page.getByTestId('usage-section')).toBeVisible()
  await expectNoHorizontalOverflow(page)
})

test('Projekt-KI mobil: über die Werkzeuge erreichbar, Übertragungsvorschau ablehnen', async () => {
  const api = new Api(page)
  // Vorbereitung über die API (die Oberfläche dafür prüft der Desktop-Ablauf): externer Test-Anbieter
  const ov = await api.get<{ profiles: Array<{ id: string; name: string }> }>('/api/textai')
  for (const p of ov.profiles.filter((x) => x.name === 'OpenAI Mobil')) await api.del(`/api/textai/profiles/${p.id}`)
  const prof = await api.post<{ id: string }>('/api/textai/profiles', { name: 'OpenAI Mobil', kind: 'openai', default_model: 'test-cloud-modell' })
  await api.put(`/api/textai/profiles/${prof.id}/key-slot`, { slot: 'testcloud' })
  await api.put('/api/textai/mode', { mode: 'hybrid' })
  await api.put(`/api/projects/${projectId}/textai/policy`, { data_scope: 'excerpts' })
  await api.put(`/api/projects/${projectId}/textai/tasks/suggest_roles`, { profile_id: prof.id })

  try {
    await page.goto(`/projekte/${projectId}/schritt/sprecher`)
    await page.getByTestId('open-tools').click()
    const tools = page.getByTestId('tools-drawer')
    await tools.getByTestId('open-project-ki').click()
    await expect(page).toHaveURL(new RegExp(`/projekte/${projectId}/ki$`))
    const task = page.locator('[data-testid="project-task"][data-task="suggest_roles"]')
    await expect(task).toContainText('Extern · OpenAI Mobil · test-cloud-modell')
    await expect(task).toContainText('Herkunft: Projekt')
    await expectNoHorizontalOverflow(page)
    await shot(page, 'mobil-09-projekt-ki')

    await page.goto(`/projekte/${projectId}/schritt/sprecher`)
    await expect(page.locator('[data-testid="ai-target-line"][data-task="suggest_roles"]')).toContainText('Extern · OpenAI Mobil')
    const jobs = async () =>
      (await api.get<Array<{ kind: string }>>(`/api/jobs?project_id=${projectId}`)).filter((j) => j.kind === 'suggest_roles').length
    const before = await jobs()
    await page.getByTestId('suggest-roles').click()
    const dlg = page.getByTestId('transfer-preview')
    await expect(dlg).toBeVisible()
    await expect(dlg.getByTestId('transfer-target').first()).toContainText('OpenAI Mobil')
    await expect(dlg.getByTestId('consent-job')).toBeVisible()
    await expectNoHorizontalOverflow(page)
    await page.waitForTimeout(400) // Einblendung abwarten
    await shot(page, 'mobil-10-vorschau')
    await dlg.getByTestId('consent-cancel').click()
    await expect(dlg).toBeHidden()
    await page.waitForTimeout(500)
    expect(await jobs()).toBe(before)
  } finally {
    await api.put(`/api/projects/${projectId}/textai/tasks/suggest_roles`, { reset: true })
    await api.put(`/api/projects/${projectId}/textai/policy`, { data_scope: 'local_only' })
    await api.put('/api/textai/mode', { mode: 'local' })
    await api.del(`/api/textai/profiles/${prof.id}`)
  }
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
