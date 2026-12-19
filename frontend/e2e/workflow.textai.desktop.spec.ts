import { expect, test, type Locator, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, login, shot } from './helpers'

/**
 * Text-KI-Anbieter über die Oberfläche (Desktop), gegen den Test-Stack im Testmodus:
 * Cloud-Formate gehen dort an den Test-Server (HOERWERK_TEXTAI_TEST_CLOUD_BASE), der Schlüssel ist ein
 * reiner Testwert als Server-Slot „testcloud“. Es verlässt keine Anfrage das Testnetz, es entstehen keine Kosten.
 *
 * Nutzt das Projekt aus workflow.desktop.spec.ts und stellt zum Schluss „Nur lokal“ wieder her.
 */
test.describe.configure({ mode: 'serial' })

const PROVIDER = 'OpenAI Test'
const CLOUD_MODEL = 'test-cloud-modell'

let page: Page
let api: Api
let projectId = ''
let providerId = ''

interface JobRow {
  id: string
  kind: string
  status: string
}

async function jobsOfKind(kind: string): Promise<JobRow[]> {
  const jobs = await api.get<JobRow[]>(`/api/jobs?project_id=${projectId}`)
  return jobs.filter((j) => j.kind === kind)
}

function card(name: string): Locator {
  return page.locator(`[data-testid="provider-card"][data-name="${name}"]`)
}

async function openSetupTab(tab: 'ki-anbieter' | 'ki-aufgaben' | 'ki-verbrauch'): Promise<void> {
  await page.goto(`/einrichtung#${tab}`)
  await expect(page.getByTestId(`setup-tab-${tab}`)).toHaveAttribute('data-state', 'active')
}

async function openStep5(): Promise<void> {
  await page.goto(`/projekte/${projectId}/schritt/skript`)
  await expect(page.getByRole('heading', { level: 1, name: 'Skript' })).toBeVisible()
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage()
  api = new Api(page)
  await login(page)
  const projects = await api.get<Array<{ id: string; title: string }>>('/api/projects')
  const p = projects.find((x) => x.title === PROJECT_TITLE)
  if (!p) throw new Error('Projekt aus dem Desktop-Ablauf fehlt')
  projectId = p.id
})

test.afterAll(async () => {
  await page?.close()
})

test('Standard nach dem Update: Nur lokal, Testumleitung sichtbar, Schlüsseleingabe ohne HTTPS gesperrt', async () => {
  await openSetupTab('ki-anbieter')
  await expect(page.getByTestId('mode-local')).toBeChecked()
  await expect(page.getByText('Testmodus: Cloud-Ziele umgeleitet')).toBeVisible()
  // Die vorhandene Ollama-Einstellung wurde als lokale Verbindung übernommen
  const local = page.locator('[data-testid="provider-card"][data-kind="ollama"]').first()
  await expect(local).toBeVisible()
  await expect(local).toContainText('Lokal')
  // Ohne Master-Schlüssel (und ohne HTTPS/Loopback) bleibt die Browser-Eingabe gesperrt
  await expect(page.getByText('Schlüsseleingabe im Browser gesperrt')).toBeVisible()
})

test('Betriebsart Hybrid, Anbieter hinzufügen, Server-Schlüssel zuordnen, Verbindung testen', async () => {
  // Reste früherer Läufe entfernen
  const ov = await api.get<{ profiles: Array<{ id: string; name: string }> }>('/api/textai')
  for (const p of ov.profiles.filter((x) => x.name === PROVIDER)) {
    await page.request.delete(`/api/textai/profiles/${p.id}`, {
      headers: { 'X-CSRF-Token': (await page.context().cookies()).find((c) => c.name === 'hoerwerk_csrf')?.value ?? '' },
    })
  }
  await page.reload()

  await page.getByTestId('mode-hybrid').click()
  await expect(page.getByText('Betriebsart gespeichert', { exact: true })).toBeVisible()
  await expect(page.getByTestId('mode-hybrid')).toBeChecked()

  await page.getByTestId('add-provider').click()
  const dlg = page.getByTestId('add-provider-dialog')
  await dlg.getByTestId('provider-kind').selectOption('openai')
  await dlg.getByTestId('provider-name').fill(PROVIDER)
  // Cloud: feste offizielle Adresse, kein freies Adressfeld
  await expect(dlg.getByTestId('provider-base-url')).toHaveCount(0)
  await dlg.getByTestId('provider-create').click()
  await expect(dlg).toBeHidden()
  const c = card(PROVIDER)
  await expect(c).toBeVisible()
  await expect(c).toContainText('Extern')
  // Im Testmodus zeigt die Karte das tatsächliche (umgeleitete) Ziel, sonst den offiziellen Host
  await expect(c.getByTestId('provider-target')).not.toBeEmpty()

  // Schlüssel: Server-Slot (Secret-Datei/Umgebung des Test-Stacks) zuordnen – kein Klartext im Browser
  await c.getByTestId('provider-key-manage').click()
  const keyDlg = page.getByTestId('key-dialog')
  await keyDlg.getByTestId('key-slot-select').selectOption('testcloud')
  await keyDlg.getByTestId('key-slot-assign').click()
  await expect(page.getByText('Server-Schlüssel zugeordnet', { exact: true })).toBeVisible()
  await keyDlg.getByRole('button', { name: 'Schließen' }).click()
  await expect(keyDlg).toBeHidden()
  await expect(c.getByTestId('provider-key')).toContainText('testcloud')

  // Verbindungstest (keine Generierung)
  await c.getByTestId('provider-test').click()
  await expect(c.getByTestId('provider-check-result')).toHaveAttribute('data-ok', 'true')
  const prof = (await api.get<{ profiles: Array<{ id: string; name: string }> }>('/api/textai')).profiles.find((x) => x.name === PROVIDER)
  providerId = prof!.id
})

test('Modelle abrufen, Standardmodell wählen, Schema-Test erst nach Vorschau', async () => {
  const c = card(PROVIDER)
  await c.getByTestId('provider-models').click()
  const picker = c.getByTestId('model-picker')
  await picker.getByTestId('model-search').fill('cloud')
  const option = picker.locator(`[data-testid="model-option"][data-model="${CLOUD_MODEL}"]`)
  await expect(option).toBeVisible()
  await option.getByRole('button', { name: 'Als Standard' }).click()
  await expect(c).toContainText(CLOUD_MODEL)

  await c.getByTestId('provider-schema-test').click()
  const dlg = page.getByTestId('schema-test-dialog')
  await expect(dlg.getByTestId('schema-test-confirm')).toHaveCount(0)
  await dlg.getByTestId('schema-test-model').fill(CLOUD_MODEL)
  await dlg.getByTestId('schema-test-preview').click()
  const info = dlg.getByTestId('schema-test-info')
  await expect(info).toContainText('(extern)')
  await expect(info).toContainText(CLOUD_MODEL)
  await expect(dlg.getByTestId('schema-test-cost')).not.toBeEmpty()
  await dlg.getByTestId('schema-test-confirm').click()
  await expect(dlg.getByTestId('schema-test-result')).toHaveAttribute('data-ok', 'true')
  await shot(page, 'ki-01-anbieter')
  await dlg.getByRole('button', { name: 'Schließen' }).first().click()
  await expect(dlg).toBeHidden()
})

test('Vorlage „Lokal analysieren, extern schreiben“ nur nach Vorschau und Speichern', async () => {
  await openSetupTab('ki-aufgaben')
  const tpl = page.getByTestId('templates')
  await tpl.getByTestId('template-select').selectOption('hybrid')
  await tpl.getByTestId('template-profile').selectOption(providerId)
  await tpl.getByTestId('template-preview').click()
  const preview = page.getByTestId('change-preview')
  // Acht Aufgaben inkl. „Stimmen beschreiben“ (Besetzung) und „Vertonung planen“ (Soundstudio) –
  // beide bleiben in der Vorlage lokal
  await expect(preview.getByTestId('change-row')).toHaveCount(8)
  await expect(preview.locator('[data-testid="change-row"][data-task="outline"]')).toContainText(PROVIDER)
  await expect(preview.locator('[data-testid="change-row"][data-task="chapter_notes"]')).toContainText('Lokal')
  await expect(preview.locator('[data-testid="change-row"][data-task="voice_briefs"]')).toContainText('Lokal')
  await expect(preview.locator('[data-testid="change-row"][data-task="sound_design"]')).toContainText('Lokal')
  // Vorschau allein ändert nichts
  const before = await api.get<{ tasks: Array<{ task: string; profile_id: string | null }> }>('/api/textai')
  expect(before.tasks.find((t) => t.task === 'outline')?.profile_id ?? null).not.toBe(providerId)
  await preview.getByTestId('change-apply').click()
  await expect(preview).toBeHidden()
  const row = page.locator('[data-testid="task-row"][data-task="outline"]')
  await expect(row.getByTestId('task-status')).toContainText(`Extern · ${PROVIDER} · ${CLOUD_MODEL}`)
  await expect(page.locator('[data-testid="task-row"][data-task="series_bible"]').getByTestId('task-status')).toContainText('Lokal')
  await shot(page, 'ki-02-aufgaben')
})

test('Projekt: Datenumfang, Überschreiben und Zurücksetzen mit sichtbarer Herkunft', async () => {
  await page.goto(`/projekte/${projectId}/ki`)
  const scope = page.getByTestId('data-scope')
  await expect(page.getByTestId('scope-local_only')).toBeChecked()
  await page.getByTestId('scope-summaries').click()
  await expect(page.getByTestId('scope-summaries')).toBeChecked()
  await expect(scope).toBeVisible()

  const outline = page.locator('[data-testid="project-task"][data-task="outline"]')
  await expect(outline).toContainText(`Extern · ${PROVIDER} · ${CLOUD_MODEL}`)
  await expect(outline).toContainText('Herkunft: Aufgabenzuordnung')
  // Projekt überschreibt: lokal statt extern
  const localId = await outline.getByTestId('project-task-profile').evaluate((el) => {
    const opts = Array.from((el as HTMLSelectElement).options)
    return opts.find((o) => o.value && o.textContent?.includes('· lokal'))?.value ?? ''
  })
  expect(localId).not.toBe('')
  await outline.getByTestId('project-task-profile').selectOption(localId)
  await outline.getByTestId('project-task-save').click()
  await expect(outline).toContainText('Herkunft: Projekt')
  await expect(outline).toContainText('Lokal ·')
  // Zurücksetzen: wieder geerbt
  await outline.getByTestId('project-task-reset').click()
  await expect(outline).toContainText('Herkunft: Aufgabenzuordnung')
  await expect(outline).toContainText(`Extern · ${PROVIDER}`)
  await shot(page, 'ki-03-projekt')
})

test('Übertragungsvorschau: Abbrechen erzeugt keinen Auftrag, Einzelfreigabe startet ihn', async () => {
  await openStep5()
  // Neue Fassung, damit der Handlungsplan extern geplant werden kann
  await page.getByRole('tab', { name: /Fassung/ }).click()
  await page.getByRole('button', { name: 'Ganz neue Fassung anlegen' }).click()
  const form = page.getByTestId('new-version-form')
  await form.getByTestId('template-plot').fill('Lena entdeckt im Logbuch eine Karte und segelt mit dem Kapitän zur Nachbarinsel.')
  await form.getByLabel('Ziellänge (Minuten)').fill('2')
  await form.getByLabel('Kapitel', { exact: true }).fill('1')
  await form.getByRole('button', { name: 'Fassung anlegen' }).click()

  const target = page.locator('[data-testid="ai-target-line"][data-task="outline"]')
  await expect(target).toContainText(`Extern · ${PROVIDER} · ${CLOUD_MODEL}`)
  await expect(target).toHaveAttribute('data-locality', 'external')
  const before = (await jobsOfKind('outline')).length

  await page.getByTestId('generate-outline').click()
  const dlg = page.getByTestId('transfer-preview')
  await expect(dlg).toBeVisible()
  await expect(dlg.getByTestId('transfer-target').first()).toContainText(PROVIDER)
  await expect(dlg.getByTestId('transfer-subtask').first()).toContainText(CLOUD_MODEL)
  await expect(dlg.getByTestId('transfer-cost').first()).not.toBeEmpty()
  await page.waitForTimeout(400) // Einblendung abwarten
  await shot(page, 'ki-04-vorschau')
  await dlg.getByTestId('consent-cancel').click()
  await expect(dlg).toBeHidden()
  await page.waitForTimeout(500)
  expect((await jobsOfKind('outline')).length).toBe(before)

  await page.getByTestId('generate-outline').click()
  await expect(dlg).toBeVisible()
  await dlg.getByTestId('consent-job').click()
  await expect(dlg).toBeHidden()
  await expect(page.getByTestId('chapter-tab').first()).toBeVisible({ timeout: 60_000 })
  await api.idle(projectId)
  const jobs = await jobsOfKind('outline')
  expect(jobs.length).toBe(before + 1)
  expect(jobs.some((j) => j.status === 'succeeded')).toBeTruthy()
})

test('Fehler mit Abhilfe „Modell wechseln“, auch nach Neuladen; danach Freigabe für die Aufgabe merken', async () => {
  // Projekt-Überschreibung mit einem Modell, das der Test-Server nicht kennt
  await page.goto(`/projekte/${projectId}/ki`)
  const scenes = page.locator('[data-testid="project-task"][data-task="scenes"]')
  await scenes.getByTestId('project-task-model').fill('gibt-es-nicht')
  await scenes.getByTestId('project-task-save').click()
  await expect(scenes).toContainText('Modell: Projekt')
  await expect(scenes).toContainText('Extern · OpenAI Test · gibt-es-nicht')

  await openStep5()
  await page.getByTestId('generate-scenes').click()
  const dlg = page.getByTestId('transfer-preview')
  await expect(dlg.getByTestId('transfer-subtask').first()).toContainText('gibt-es-nicht')
  await dlg.getByTestId('consent-job').click()
  await expect(dlg).toBeHidden()
  await api.idle(projectId)
  const failed = (await jobsOfKind('scenes')).find((j) => j.status === 'failed')
  expect(failed, 'Szenen-Auftrag sollte mit unbekanntem Modell fehlschlagen').toBeTruthy()

  const remedy = page.getByTestId('remedy-action').filter({ hasText: 'Modell wechseln' }).first()
  await expect(remedy).toBeVisible()
  await page.reload()
  await expect(page.getByTestId('remedy-action').filter({ hasText: 'Modell wechseln' }).first()).toBeVisible()
  await shot(page, 'ki-05-abhilfe')

  // Abhilfe führt zu den KI-Einstellungen des Projekts; Überschreibung zurücksetzen
  await page.getByTestId('remedy-action').filter({ hasText: 'Modell wechseln' }).first().click()
  await expect(page).toHaveURL(new RegExp(`/projekte/${projectId}/ki`))
  await scenes.getByTestId('project-task-reset').click()
  await expect(scenes).toContainText('Herkunft: Aufgabenzuordnung')

  // Erneut starten und die Freigabe für diese Aufgabe im Projekt merken
  await openStep5()
  await page.getByTestId('generate-scenes').click()
  await expect(dlg).toBeVisible()
  await dlg.getByTestId('consent-task').click()
  await expect(dlg).toBeHidden()
  await expect(page.getByTestId('script-block').first()).toBeVisible({ timeout: 60_000 })
  await api.idle(projectId)
  expect((await jobsOfKind('scenes')).some((j) => j.status === 'succeeded')).toBeTruthy()
  // Der erfolgreiche Auftrag zeigt, welches Ziel tatsächlich verwendet wurde
  await expect(page.getByTestId('ai-used').first()).toContainText(CLOUD_MODEL)
})

test('Freigabe widerrufen: gilt sofort und auch nach Neuladen', async () => {
  await page.goto(`/projekte/${projectId}/ki`)
  const active = page.locator('[data-testid="consent-row"][data-scope="task"][data-active="true"]')
  await expect(active).toHaveCount(1)
  await expect(active.first()).toContainText('Szenen schreiben')
  await active.first().getByTestId('consent-revoke').click()
  await expect(active).toHaveCount(0)
  await expect(page.locator('[data-testid="consent-row"][data-scope="task"]').first()).toContainText('Widerrufen')
  await page.reload()
  await expect(page.locator('[data-testid="consent-row"][data-scope="task"][data-active="true"]')).toHaveCount(0)
  // Serverseitig: der nächste Szenen-Plan verlangt wieder eine Freigabe
  const consents = await api.get<{ consents: Array<{ scope: string; revoked_at: string | null }> }>(`/api/projects/${projectId}/textai`)
  expect(consents.consents.filter((c) => c.scope === 'task' && !c.revoked_at)).toHaveLength(0)
})

test('Verbrauch sichtbar, dann zurück zu „Nur lokal“ und Verbindung mit Hinweis auf Betroffene löschen', async () => {
  await openSetupTab('ki-verbrauch')
  await expect(page.getByTestId('usage-section')).toBeVisible()
  await expect(page.getByTestId('usage-row').first()).toBeVisible()

  await openSetupTab('ki-aufgaben')
  await page.getByTestId('template-select').selectOption('local')
  await page.getByTestId('template-preview').click()
  await page.getByTestId('change-preview').getByTestId('change-apply').click()
  await expect(page.locator('[data-testid="task-row"][data-task="outline"]').getByTestId('task-status')).toContainText('Lokal')

  await openSetupTab('ki-anbieter')
  await page.getByTestId('mode-local').click()
  await expect(page.getByTestId('mode-local')).toBeChecked()
  const c = card(PROVIDER)
  await c.getByTestId('provider-delete').click()
  const dlg = page.getByTestId('remove-provider-dialog')
  await expect(dlg).toBeVisible()
  await dlg.getByRole('button', { name: 'Löschen' }).click()
  await expect(card(PROVIDER)).toHaveCount(0)
  const ov = await api.get<{ mode: string; profiles: Array<{ name: string }> }>('/api/textai')
  expect(ov.mode).toBe('local')
  expect(ov.profiles.some((p) => p.name === PROVIDER)).toBeFalsy()
})
