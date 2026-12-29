import { expect, test, type Locator, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, login, projectIdFrom, shot } from './helpers'

/**
 * Zusätzliche Audioressourcen über die Oberfläche: hochladen und beschreiben (Schritt 1), im Skript platzieren
 * (Schritt 5), für die Produktion ordnen und übersteuern (Schritt 7), Übergang anhören, vollständig produzieren.
 *
 * Nutzt das Projekt aus workflow.desktop.spec.ts und läuft deshalb zuletzt (Dateiname): Es entsteht eine weitere
 * freigegebene Fassung. Die Töne sind selbst erzeugte Sinussignale.
 */
test.describe.configure({ mode: 'serial' })

interface Resource {
  id: string
  title: string
  sha256: string
  rights_confirmed_at: string | null
  status: string
}
interface Production {
  id: string
  kind: string
  status: string
  exports: Array<{ kind: string; duration: number | null }>
  resources: { count: number; seconds: number; skipped: boolean; titles: string[] } | null
}

let page: Page
let api: Api
let projectId = ''

function wav(seconds: number, freq: number): Buffer {
  const rate = 44100
  const n = Math.round(rate * seconds)
  const buf = Buffer.alloc(44 + n * 2)
  buf.write('RIFF', 0)
  buf.writeUInt32LE(36 + n * 2, 4)
  buf.write('WAVEfmt ', 8)
  buf.writeUInt32LE(16, 16)
  buf.writeUInt16LE(1, 20)
  buf.writeUInt16LE(1, 22)
  buf.writeUInt32LE(rate, 24)
  buf.writeUInt32LE(rate * 2, 28)
  buf.writeUInt16LE(2, 32)
  buf.writeUInt16LE(16, 34)
  buf.write('data', 36)
  buf.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(6000 * Math.sin((2 * Math.PI * freq * i) / rate)), 44 + i * 2)
  return buf
}

const step = (key: string) => page.goto(`/projekte/${projectId}/schritt/${key}`)
const resourceCard = (title: string): Locator => page.getByRole('listitem', { name: `Audioressource ${title}` })
const cueResource = (title: string): Locator => page.getByTestId('cue-resource').and(page.getByRole('listitem', { name: title, exact: true }))
const library = async () => (await api.get<{ resources: Resource[] }>(`/api/projects/${projectId}/resources`)).resources
/** Titel der Einspielungen in Abspielfolge */
const sequence = () => page.getByTestId('sequence-insert').locator('p.font-semibold').allTextContents()

test.beforeAll(async ({ browser }) => {
  // Eigener Kontext statt browser.newPage(): nur so lässt sich ein zweiter Tab derselben Sitzung öffnen
  page = await (await browser.newContext()).newPage()
  api = new Api(page)
  await login(page)
  await page.getByRole('button', { name: `Weiterarbeiten an ${PROJECT_TITLE}` }).click()
  await expect(page).toHaveURL(/\/schritt\//)
  projectId = projectIdFrom(page)
  // Definierter Ausgangspunkt: die Text-KI-Tests lassen einen Entwurf mit nur einem Kapitel zurück
  const { draft_id } = await api.get<{ draft_id: string | null }>(`/api/projects/${projectId}/script`)
  if (draft_id) await api.del(`/api/script-versions/${draft_id}`)
  for (const r of await library()) await api.del(`/api/resources/${r.id}?force=true`)
})

test.afterAll(async () => {
  await page?.context().close()
})

test('Schritt 1: Audioressourcen hochladen, beschreiben und Rechte bestätigen', async () => {
  await step('quellen')
  await expect(page.getByTestId('dropzone')).toBeVisible()
  const sources = await page.getByTestId('source-card').count()
  await page.getByRole('tab', { name: 'Zusätzliche Audioressourcen' }).click()
  await expect(page.getByText(/nicht transkribiert, nicht ausgewertet und nie zum Klonen/)).toBeVisible()
  await expect(page.getByTestId('resource-dropzone')).toBeVisible()

  await page.getByTestId('resource-upload-type').selectOption('intro')
  await page.getByTestId('resource-file-input').setInputFiles([
    { name: 'intro.wav', mimeType: 'audio/wav', buffer: wav(1.5, 440) },
    { name: 'titelmusik.wav', mimeType: 'audio/wav', buffer: wav(2, 330) },
    { name: 'trenner.wav', mimeType: 'audio/wav', buffer: wav(0.8, 660) },
  ])
  await expect(page.getByTestId('resource-card')).toHaveCount(3)
  await expect(page.getByTestId('resource-card').getByText('Rechte bestätigen')).toHaveCount(3)

  // Typ ändert die Standardplatzierung; Titel bleibt frei wählbar
  await resourceCard('titelmusik').getByTestId('resource-type').selectOption('theme')
  await resourceCard('trenner').getByTestId('resource-type').selectOption('transition')
  await expect(resourceCard('trenner').getByTestId('resource-placement')).toHaveValue('between')
  await resourceCard('titelmusik').getByTestId('resource-title').fill('Titelmelodie')
  await resourceCard('titelmusik').getByTestId('resource-title').press('Enter')
  await expect(resourceCard('Titelmelodie')).toBeVisible()
  for (const title of ['intro', 'Titelmelodie', 'trenner']) {
    await resourceCard(title).getByTestId('resource-rights').click()
    await expect(resourceCard(title).getByText('Bereit', { exact: true })).toBeVisible()
  }
  await shot(page, '20-audioressourcen')

  // Bleibt nach dem Neuladen erhalten und zählt nie als Quelle
  await page.reload()
  await expect(page.getByTestId('source-card')).toHaveCount(sources)
  await page.getByTestId('tab-resources').click()
  await expect(resourceCard('Titelmelodie')).toBeVisible()
  await api.idle(projectId)
  expect((await library()).every((r) => r.status === 'ready' && r.rights_confirmed_at)).toBe(true)
  const jobs = await api.get<Array<{ kind: string; params: Record<string, unknown> }>>(`/api/jobs?project_id=${projectId}`)
  const ids = new Set((await library()).map((r) => r.id))
  expect(jobs.filter((j) => j.kind !== 'prepare_resource' && ids.has(String(j.params?.source_id)))).toHaveLength(0)
})

test('Schritt 5: im Skript platzieren – sichtbar, aber nie Teil des Textes', async () => {
  await step('skript')
  await page.getByRole('button', { name: 'Neue Version bearbeiten' }).click()
  await expect(page.getByTestId('approve-script')).toBeVisible()
  // Vorgaben gelten bereits
  await expect(page.getByTestId('cue-marker').filter({ hasText: 'intro' }).first()).toBeVisible()
  const words = await page.getByTestId('script-stats').textContent()

  const block = page.getByTestId('script-block').nth(1)
  await block.getByRole('button', { name: 'Blockaktionen' }).click()
  await page.getByRole('menuitem', { name: 'Vor diesem Block …' }).click()
  const dialog = page.getByTestId('placement-dialog')
  await dialog.getByTestId('placement-resource').selectOption({ label: 'trenner' })
  await dialog.getByTestId('placement-submit').click()
  const marker = page.getByTestId('cue-marker').filter({ hasText: 'Vor Textabschnitt' })
  await expect(marker).toContainText('nicht gesprochen')
  await expect(page.getByTestId('script-stats')).toHaveText(words ?? '')

  await page.getByTestId('cue-panel-toggle').click()
  await expect(cueResource('trenner').getByTestId('cue-row')).toContainText('Vor Textabschnitt')
  await shot(page, '21-skript-audioressourcen')
  await page.getByTestId('approve-script').click()
  await page.getByRole('alertdialog').getByRole('button', { name: /freigeben/i }).click()
  await expect(page.getByTestId('approve-script')).toHaveCount(0)
})

test('Schritt 7: Reihenfolge, Übersteuerung und bewusster Verzicht', async () => {
  await step('produktion')
  const panel = page.getByTestId('cue-panel')
  await expect(panel.getByRole('heading', { name: 'Audioressourcen & Abspielreihenfolge' })).toBeVisible()
  await expect.poll(async () => (await sequence()).slice(0, 2)).toEqual(['intro', 'Titelmelodie'])

  // Reihenfolge am Buchanfang per Tastatur tauschen
  await panel.getByRole('button', { name: 'Titelmelodie früher abspielen' }).focus()
  await page.keyboard.press('Enter')
  await expect.poll(async () => (await sequence()).slice(0, 2)).toEqual(['Titelmelodie', 'intro'])

  // Platzierung aus dem Skript nur für diese Produktion abschalten und wieder übernehmen
  const row = cueResource('trenner').getByTestId('cue-row')
  await row.getByLabel('Aktiv').click()
  await expect(row).toContainText('Produktion (Schritt 7)')
  await row.getByRole('button', { name: /auf das Skript zurücksetzen/ }).click()
  await expect(row).toContainText('Skript (Schritt 5)')

  // Ohne alles: Platzierungen bleiben gespeichert
  const before = await sequence()
  await panel.getByTestId('without-resources').click()
  await expect(panel.getByText(/Alle Platzierungen bleiben gespeichert/)).toBeVisible()
  await panel.getByTestId('without-resources').click()
  await expect.poll(sequence).toEqual(before)
  await page.reload()
  await expect.poll(sequence).toEqual(before)
  await shot(page, '22-abspielreihenfolge')
})

test('Fehlende Rechte sperren nur verwendete Dateien', async () => {
  const theme = (await library()).find((r) => r.title === 'Titelmelodie')!
  await api.post(`/api/resources/${theme.id}/rights`, { confirmed: false })
  await step('produktion')
  await expect(page.getByTestId('cue-problems')).toContainText('Nutzungsrechte')
  await expect(page.getByTestId('start-production')).toBeDisabled()
  await page.getByTestId('exclude-resource').click()
  await expect(page.getByTestId('cue-problems')).toHaveCount(0)
  await expect(page.getByTestId('start-production')).toBeEnabled()
  await api.post(`/api/resources/${theme.id}/rights`, { confirmed: true })
  await cueResource('Titelmelodie').getByLabel('In dieser Produktion').click()
  await expect.poll(async () => (await sequence())[0]).toBe('Titelmelodie')
})

test('Übergang anhören und vollständig produzieren', async () => {
  await page.getByTestId('boundary-preview').first().click()
  await expect(page.getByTestId('play-boundary')).toBeVisible({ timeout: 120_000 })
  await page.getByTestId('play-boundary').click()

  const planned = (await sequence()).length
  await page.getByTestId('start-production').click()
  const confirm = page.getByTestId('confirm-production')
  await expect(confirm.getByTestId('confirm-resources')).toContainText(`${planned} Einspielungen`)
  await confirm.getByRole('button', { name: 'Hörbuch erzeugen' }).click()
  await expect(confirm).toBeHidden()
  const list = () => api.get<Production[]>(`/api/projects/${projectId}/productions`)
  await expect
    .poll(async () => (await list()).find((p) => p.kind === 'full')?.status, { timeout: 240_000, intervals: [1000, 2000] })
    .toBe('done')

  // Neue Produktion enthält die Einspielungen, die ältere Fassung ohne sie ist entsprechend kürzer
  const full = (await list()).filter((p) => p.kind === 'full')
  expect(full[0].resources).toMatchObject({ count: planned, skipped: false })
  expect(new Set(full[0].resources!.titles)).toEqual(new Set(['Titelmelodie', 'intro', 'trenner']))
  for (const kind of ['m4b', 'mp3_full', 'wav_master']) expect(full[0].exports.some((e) => e.kind === kind)).toBe(true)
  await expect(page.getByTestId('production-card').first()).toContainText(`mit ${planned} Einspielungen`)
  await shot(page, '23-produktion-mit-audioressourcen')
})

test('Umschalten auf „ohne“ macht die Produktion veraltet – auch in einem zweiten Tab', async () => {
  const other = await page.context().newPage()
  await other.goto(`/projekte/${projectId}/schritt/produktion`)
  const card = other.getByTestId('production-card').first()
  await expect(card).toBeVisible()
  await expect(card.getByText('Nicht mehr aktuell')).toHaveCount(0)
  await expect(other.getByTestId('without-resources')).not.toBeChecked()

  await page.getByTestId('without-resources').click()
  await expect(page.getByTestId('production-card').first().getByText('Nicht mehr aktuell')).toBeVisible()
  // Ohne Neuladen und ohne Fokuswechsel, allein durch das Live-Ereignis
  await expect(other.getByTestId('without-resources')).toBeChecked()
  await expect(card.getByText('Nicht mehr aktuell')).toBeVisible()

  await other.getByTestId('without-resources').click()
  await expect(page.getByTestId('without-resources')).not.toBeChecked()
  await expect(page.getByTestId('production-card').first().getByText('Nicht mehr aktuell')).toHaveCount(0)
  await other.close()
})
