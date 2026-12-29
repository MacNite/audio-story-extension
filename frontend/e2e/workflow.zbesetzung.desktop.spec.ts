import { expect, test, type Locator, type Page } from '@playwright/test'
import { Api, login, shot } from './helpers'

/**
 * Besetzungsabgleich (Schritt 4) in einem eigenen, synthetischen Projekt: Figuren der Serienbibel ohne
 * Rolle oder Stimme werden sichtbar, als Rolle übernommen, bekommen eine Stimmvorgabe und daraus
 * Stimmvarianten (Test-Engine). Auswählen und Bestätigen bleiben bewusste Schritte in der Rollenkarte.
 *
 * Läuft nach den übrigen Desktop-Abläufen (Dateiname) und räumt sein Projekt selbst auf.
 */
test.describe.configure({ mode: 'serial' })

const TITLE = 'Besetzung – UI-Test'
const BIBLE = {
  premise: 'Eine junge Fischerin entdeckt, warum das alte Leuchtfeuer flackert.',
  setting: 'Eine kleine Nordseeinsel im Herbst.',
  tone: 'ruhig, geheimnisvoll',
  characters: [
    { name: 'Frieda Larsen', description: 'Junge Fischerin, Anfang zwanzig, neugierig und mutig.' },
    { name: 'Jonte', description: 'Friedas Großvater, alter Leuchtwärter, brummig, warmherzig.' },
    { name: 'Hafenkatze Mimi', description: 'Streunt über den Kai, spricht nicht.' },
  ],
  relationships: [],
  events: [],
  open_threads: [],
}

let page: Page
let api: Api
let projectId = ''

function person(name: string): Locator {
  return page.locator(`[data-testid="casting-person"][data-name="${name}"]`)
}

function card(name: string): Locator {
  return page.locator(`[data-testid="role-voice-card"][data-role-name="${name}"]`)
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage()
  api = new Api(page)
  await login(page)
  const projects = await api.get<Array<{ id: string; title: string }>>('/api/projects')
  for (const p of projects.filter((x) => x.title === TITLE)) await api.del(`/api/projects/${p.id}`)
  const p = await api.post<{ id: string }>('/api/projects', { title: TITLE, kind: 'radio_play' })
  projectId = p.id
  await api.put(`/api/projects/${projectId}/bible`, { content: BIBLE })
  // Eine Rolle gibt es schon (z. B. aus Schritt 3) – mit abweichender Schreibweise
  await api.post(`/api/projects/${projectId}/roles`, { name: 'Frieda', kind: 'character' })
})

test.afterAll(async () => {
  if (projectId) await api.del(`/api/projects/${projectId}`)
  await page?.close()
})

test('Figuren ohne Rolle und Stimme erkennen, übernehmen und Stimmen entwerfen', async () => {
  await page.goto(`/projekte/${projectId}/schritt/stimmen#besetzung`)
  const panel = page.getByTestId('casting-panel')
  await expect(panel).toBeVisible()
  await expect(person('Frieda')).toHaveAttribute('data-status', 'voice_missing')
  await expect(person('Frieda')).toContainText('Teilname von „Frieda Larsen“')
  await expect(person('Jonte')).toHaveAttribute('data-status', 'role_missing')
  await expect(person('Hafenkatze Mimi')).toHaveAttribute('data-status', 'role_missing')

  // Die Katze spricht nicht: ausblenden statt besetzen
  await person('Hafenkatze Mimi').getByTestId('casting-ignore').click()
  await expect(panel.getByTestId('casting-open').locator('[data-name="Hafenkatze Mimi"]')).toHaveCount(0)
  await expect(panel.getByTestId('casting-summary')).toContainText('1 ausgeblendet')

  // Jonte als Rolle übernehmen – mit Beschreibung aus der Bibel und regelbasierter Stimmvorgabe
  await panel.getByTestId('casting-create-roles').click()
  await expect(person('Jonte')).toHaveAttribute('data-status', 'voice_missing')
  await expect(person('Jonte').getByTestId('casting-brief')).toContainText('Probesatz')
  await expect(card('Jonte')).toBeVisible()

  // Friedas Vorgabe von Hand anpassen
  await person('Frieda').getByRole('button', { name: 'Stimmvorgabe von Frieda bearbeiten' }).click()
  const editor = person('Frieda').getByTestId('brief-editor')
  await editor.getByTestId('brief-instruct').fill('Junge Frau, Mitte zwanzig, klar und entschlossen, leicht rauer Klang')
  await editor.getByTestId('brief-sample').fill('Ich bin Frieda, und ich fahre heute noch raus.')
  await editor.getByTestId('brief-save').click()
  await expect(person('Frieda').getByTestId('casting-brief')).toContainText('(bearbeitet)')

  // Beide offenen Rollen sind vorausgewählt: Stimmen aus den Vorgaben entwerfen
  const design = panel.getByTestId('casting-design')
  await expect(design).toContainText('(2)')
  await design.click()
  await expect(card('Frieda').getByTestId('design-candidate')).toHaveCount(2, { timeout: 60_000 })
  await expect(card('Jonte').getByTestId('design-candidate')).toHaveCount(2, { timeout: 60_000 })
  // Das Stimmdesign übernimmt die Vorgabe als Startwert
  await expect(card('Frieda').getByTestId('design-instruct')).toHaveValue(/leicht rauer Klang/)
  await expect(person('Frieda')).toHaveAttribute('data-status', 'confirm')
  await shot(page, 'besetzung-01-abgleich')

  // Bestätigen bleibt eine bewusste Entscheidung in der Rollenkarte
  const frieda = card('Frieda')
  await frieda.getByTestId('design-candidate').first().getByRole('button', { name: 'Auswählen' }).click()
  await frieda.getByRole('button', { name: 'Version 1 bestätigen' }).click()
  await expect(frieda.getByText('Version 1 bestätigt')).toBeVisible()
  await expect(panel.getByTestId('casting-open').locator('[data-name="Frieda"]')).toHaveCount(0)

  // Schritt 5 weist auf die offene Besetzung hin und führt zurück
  await page.goto(`/projekte/${projectId}/schritt/skript`)
  const hint = page.getByTestId('casting-hint')
  await expect(hint).toContainText('1 Stimme noch zu bestätigen')
  await hint.getByRole('button', { name: 'Besetzung prüfen' }).click()
  await expect(page).toHaveURL(/\/schritt\/stimmen#besetzung$/)
  await expect(person('Jonte')).toHaveAttribute('data-status', 'confirm')
})

test('Standardstimme für eine Rolle ohne Hörprobe', async () => {
  await api.post(`/api/projects/${projectId}/roles`, { name: 'Bote', kind: 'character' })
  await page.goto(`/projekte/${projectId}/schritt/stimmen`)
  const bote = card('Bote')
  await expect(bote.getByTestId('basis-missing')).toContainText('Keine geeignete Hörprobe – bitte in Schritt 3 zuordnen/erstellen')
  await expect(bote.getByTestId('choose-reference')).toBeDisabled()
  await bote.getByTestId('choose-standard').click()
  await expect(bote.getByTestId('standard-voice-select')).not.toHaveValue('')
  await bote.getByRole('button', { name: 'Übernehmen', exact: true }).click()
  await bote.getByRole('button', { name: 'Version 1 bestätigen' }).click()
  await expect(bote.getByText('Version 1 bestätigt')).toBeVisible()
})

test('Nur vorhandene Rollen: aus der Serienbibel entstehen keine neuen', async () => {
  await api.post(`/api/projects/${projectId}/casting/ignore`, { name: 'Hafenkatze Mimi', ignored: false })
  await page.goto(`/projekte/${projectId}/schritt/skript`)
  await page.getByRole('switch', { name: 'Nur vorhandene Rollen verwenden' }).click()
  await expect(page.getByTestId('role-limit')).toHaveAttribute('data-active', 'true')
  await page.getByRole('tab', { name: /Serienbibel/ }).click()
  await expect(page.getByTestId('bible-role-problem')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Hafenkatze Mimi als Rolle übernehmen' })).toHaveCount(0)
  await page.goto(`/projekte/${projectId}/schritt/stimmen#besetzung`)
  await expect(page.getByTestId('casting-existing-only')).toBeVisible()
  await expect(page.getByTestId('casting-create-roles')).toHaveCount(0)
})
