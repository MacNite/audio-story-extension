import { expect, test, type Locator, type Page } from '@playwright/test'
import { Api, audio, login, projectIdFrom, shot } from './helpers'

/**
 * Manueller Sprecher- und Rollen-Editor: ein Projekt nur mit Transkript, ganz ohne Sprechererkennung,
 * von der ersten Zuordnung bis zum Stimmenstudio und Skript – dazu Korrektur automatisch erkannter Stellen.
 */
test.describe.configure({ mode: 'serial' })

const TITLE = 'Sandvik – Editor-Test'
interface Seg {
  id: string
  start: number
  end: number
  text: string
  speaker_id: string | null
  role_id: string | null
  manual: boolean
}

let page: Page
let api: Api
let projectId = ''
let sources: { id: string; name: string }[] = []

const editor = () => page.getByTestId('speaker-timeline')
const inspector = () => page.getByTestId('editor-inspector')
const blocks = () => page.getByTestId('timeline-segment')
const segs = async (i = 0) => (await api.get<{ segments: Seg[] }>(`/api/sources/${sources[i].id}/speaker-timeline?detail=true`)).segments
const saved = () => expect(page.getByTestId('editor-saved')).toHaveText('Gespeichert')
const spot = async (l: Locator) => (await l.boundingBox())!

/** Zeitbereich auf der Audiospur ziehen (Sekunden der Folge). */
async function dragRange(from: number, to: number): Promise<void> {
  const track = page.getByTestId('track-audio')
  const all = await segs()
  await page.getByTestId('track-assignment').scrollIntoViewIfNeeded()
  // Maßstab an einem sichtbaren Block ablesen, damit der Test von der Zoomstufe unabhängig bleibt
  const first = await spot(blocks().first())
  const pps = first.width / (all[0].end - all[0].start)
  const x0 = first.x - all[0].start * pps
  const box = await spot(track)
  const y = box.y + box.height / 2
  await page.mouse.move(x0 + from * pps, y)
  await page.mouse.down()
  await page.mouse.move(x0 + ((from + to) / 2) * pps, y, { steps: 4 })
  await page.mouse.move(x0 + to * pps, y, { steps: 4 })
  await page.mouse.up()
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage()
  api = new Api(page)
})

test.afterAll(async () => {
  if (projectId) await api.del(`/api/projects/${projectId}`)
  await page?.close()
})

test('Vorbereitung: Projekt mit zwei transkribierten Folgen, keine Sprecher', async () => {
  await login(page)
  await page.getByRole('button', { name: 'Neues Projekt' }).click()
  const dialog = page.getByRole('dialog', { name: 'Neues Projekt' })
  await dialog.getByLabel('Titel').fill(TITLE)
  await dialog.getByRole('button', { name: 'Projekt anlegen' }).click()
  await expect(page).toHaveURL(/\/schritt\/quellen$/)
  projectId = projectIdFrom(page)
  await page.getByTestId('file-input').setInputFiles([audio('buch-a-leuchtturm.m4b'), audio('buch-b-nebel.mp3')])
  await expect(page.getByTestId('source-card')).toHaveCount(2, { timeout: 60_000 })
  await api.idle(projectId)
  for (const box of await page.getByTestId(/^rights-/).all()) {
    await box.click()
    await expect(box).toHaveAttribute('data-state', 'checked')
  }
  await page.getByRole('button', { name: 'Transkription starten' }).click()
  await expect(page).toHaveURL(/\/schritt\/transkript$/)
  await api.idle(projectId)
  sources = (await api.get<{ sources: { id: string; name: string }[] }>(`/api/projects/${projectId}/speaker-editor`)).sources
  expect(sources).toHaveLength(2)
})

test('Einstieg: beide Wege gleichwertig, Modus wählen', async () => {
  await page.goto(`/projekte/${projectId}/schritt/sprecher`)
  await expect(page.getByTestId('start-manual')).toBeVisible()
  await expect(page.getByTestId('start-automatic')).toBeEnabled()
  await shot(page, 'editor-0-einstieg')
  await page.getByTestId('start-manual').click()
  await expect(page).toHaveURL(/ansicht=zeitleiste/)
  await page.getByTestId('mode-separate').click()
  await expect(page.getByTestId('mode-select')).toHaveValue('separate')

  // Drei gleichzeitig sichtbare Spuren, alles offen
  await expect(page.getByTestId('track-names')).toContainText('Audio')
  await expect(page.getByTestId('track-audio')).toBeVisible()
  await expect(page.getByTestId('track-text')).toBeVisible()
  await expect(page.getByTestId('track-assignment')).toBeVisible()
  await expect(page.locator('[data-testid="assignment-speaker"][data-state="open"]').first()).toBeVisible()
  await expect(page.getByTestId('editor-progress')).toContainText('0 von')
  await shot(page, 'editor-1-leer')
})

test('Klick wählt, Sprecher und Rolle anlegen, weiter und mit Zifferntaste zuordnen', async () => {
  await blocks().first().click()
  await expect(inspector()).toContainText('1 Abschnitt')
  await expect(page.getByTestId('assign-next')).toBeDisabled()
  await page.getByTestId('pick-speaker').selectOption('new')
  await page.getByTestId('new-speaker-name').fill('Anna')
  await page.getByTestId('pick-role').selectOption('new')
  await page.getByTestId('new-role-name').fill('Erzählerin')
  await inspector().getByText('Ist der Erzähler').click()
  await expect(page.getByTestId('assign-next')).toHaveText('Verknüpfen, zuordnen und weiter')
  await page.getByTestId('assign-next').click()
  await saved()
  // Weiter zur nächsten offenen Stelle
  await expect(blocks().nth(1)).toHaveAttribute('aria-selected', 'true')

  // Zweites Paar, danach nur noch Zifferntasten
  await page.getByTestId('pick-speaker').selectOption('new')
  await page.getByTestId('new-speaker-name').fill('Berta')
  await page.getByTestId('pick-role').selectOption('new')
  await page.getByTestId('new-role-name').fill('Lena')
  await page.getByTestId('new-role-name').press('Enter')
  await expect(blocks().nth(2)).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('quick-assign').getByRole('button')).toHaveCount(2)
  await page.getByTestId('track-text').focus()
  await page.keyboard.press('1')
  await expect(blocks().nth(3)).toHaveAttribute('aria-selected', 'true')
  const s = await segs()
  expect(s[2].speaker_id).toBe(s[0].speaker_id)
  expect(s[2].role_id).toBe(s[0].role_id)
  expect(s[1].speaker_id).not.toBe(s[0].speaker_id)
  expect(s[3].speaker_id).toBeNull()
  await shot(page, 'editor-2-zugeordnet')
})

test('Rückgängig per Tastatur nur im Editor, nicht im Textfeld', async () => {
  await page.getByTestId('editor-search').focus()
  await page.keyboard.press('Control+z')
  await page.waitForTimeout(400)
  expect((await segs())[2].speaker_id).not.toBeNull()
  await blocks().nth(2).click()
  await page.keyboard.press('Control+z')
  await expect.poll(async () => (await segs())[2].speaker_id).toBeNull()
  // Erneut zuordnen und neu laden: Folge, Ansicht und Zuordnung bleiben
  await expect(page.locator('[data-testid="assignment-speaker"]').nth(2)).toHaveAttribute('data-state', 'open')
  await blocks().nth(2).click()
  await page.keyboard.press('1')
  await expect.poll(async () => (await segs())[2].speaker_id).not.toBeNull()
  await page.reload()
  await expect(page.locator('[data-testid="assignment-speaker"]').nth(2)).toHaveAttribute('data-state', 'manual')
})

test('Bereich ziehen: auf Abschnitte und an Wortgrenzen, mit Teilung', async () => {
  const before = await segs()
  // Zwei lange Nachbarn; ein Abschnitt zählt, sobald er überwiegend im Bereich liegt
  const k = before.findIndex((x, i) => i > 2 && !x.speaker_id && x.end - x.start > 4 && before[i - 1].end - before[i - 1].start < 3)
  const [a, b] = [before[k - 1], before[k]]
  await dragRange(a.start + 0.3, b.end - 0.6)
  await expect(page.getByTestId('range-overlay')).toBeVisible()
  // Standard: ganze Abschnitte, keine Teilung
  await expect(inspector()).toContainText('2 Abschnitte')
  await expect(page.getByTestId('cut-notice')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('range-overlay')).toHaveCount(0)

  // Wörter: nur ein Teil des Abschnitts – der Rest bleibt unverändert
  await editor().getByRole('radio', { name: 'Wörter' }).click()
  await dragRange(b.start - 0.15, b.start + (b.end - b.start) / 2)
  await expect(page.getByTestId('cut-notice')).toBeVisible()
  await expect(page.getByTestId('assign')).toContainText('Teilen')
  await shot(page, 'editor-3-bereich')
  await page.getByTestId('pick-speaker').selectOption({ label: 'Anna' })
  await page.getByTestId('pick-role').selectOption({ label: 'Erzählerin (Erzähler)' })
  await page.getByTestId('assign').click()
  await expect.poll(async () => (await segs()).length).toBe(before.length + 1)
  const after = await segs()
  expect(after[k].speaker_id).toBe(after[0].speaker_id)
  expect(after[k + 1].speaker_id).toBeNull()
  expect(`${after[k].text} ${after[k + 1].text}`).toBe(b.text)
  expect(after[k].end).toBeLessThanOrEqual(after[k + 1].start)

  // Eine Rückgängig-Aktion fügt wieder zusammen
  await page.getByTestId('editor-undo').click()
  await expect.poll(async () => (await segs()).length).toBe(before.length)
  await editor().getByRole('radio', { name: 'Abschnitte' }).click()
})

test('Auswahl hören: exaktes Ende, Wiederholung und Folgenwechsel', async () => {
  const s = (await segs())[1]
  await blocks().nth(1).click()
  await page.getByTestId('play-selection').click()
  await expect(page.getByTestId('editor-play')).toHaveAccessibleName('Pause')
  await expect(page.getByTestId('editor-play')).toHaveAccessibleName('Wiedergabe', { timeout: 15_000 })
  const at = await page.evaluate(() => document.querySelector('audio')!.currentTime)
  expect(Math.abs(at - s.end)).toBeLessThan(0.15)

  await page.getByTestId('editor-loop').click()
  await page.getByTestId('play-selection').click()
  // Läuft über das Ende hinaus weiter – wieder am Anfang
  await page.waitForTimeout((s.end - s.start) * 1000 + 1200)
  const again = await page.evaluate(() => {
    const el = document.querySelector('audio')!
    return { t: el.currentTime, paused: el.paused }
  })
  expect(again.paused).toBe(false)
  expect(again.t).toBeGreaterThanOrEqual(s.start - 0.1)
  expect(again.t).toBeLessThan(s.end + 0.1)

  await page.getByTestId('editor-source').selectOption(sources[1].id)
  await expect(page).toHaveURL(new RegExp(`folge=${sources[1].id}`))
  await expect.poll(() => page.evaluate(() => document.querySelector('audio')!.paused)).toBe(true)
  await page.getByTestId('editor-source').selectOption(sources[0].id)
  await expect(page.getByTestId('editor-loop')).toHaveAttribute('aria-pressed', 'false')
})

test('Zoom, Suche, Filter und Mehrfachauswahl', async () => {
  const width = async () => (await spot(blocks().first())).width
  await expect(blocks().first()).toBeVisible()
  const w = await width()
  await editor().getByRole('button', { name: 'Vergrößern' }).click()
  await expect.poll(width).toBeGreaterThan(w * 1.5)
  await editor().getByRole('button', { name: 'Einpassen' }).click()
  await expect(page.getByTestId('editor-zoom')).toHaveText('1×')

  await page.getByTestId('editor-search').fill('Logbuch')
  await page.getByTestId('editor-search').press('Enter')
  await expect(page.getByTestId('selection-text')).toContainText('Logbuch')
  await page.getByTestId('editor-search').fill('')

  await blocks().nth(3).click()
  await blocks().nth(5).click({ modifiers: ['ControlOrMeta'] })
  await expect(page.getByTestId('timeline-selection')).toContainText('2 markiert')
  await expect(inspector()).toContainText('Nicht zusammenhängend')
  await page.keyboard.press('2')
  await saved()
  await expect.poll(async () => (await segs())[5].speaker_id).not.toBeNull()

  await page.getByTestId('editor-filter').selectOption('no_speaker')
  const n = (await segs()).filter((x) => !x.speaker_id).length
  await expect(page.getByTestId('segment-list').getByRole('button')).toHaveCount(Math.min(n, 14))
  await page.getByTestId('editor-filter').selectOption('all')
})

test('Eine Person spricht mehrere Rollen; der Wechsel auf 1:1 zeigt den Widerspruch', async () => {
  await blocks().nth(1).click()
  await page.getByTestId('pick-speaker').selectOption({ label: 'Anna' })
  await page.getByTestId('assign').click()
  // Anna war bisher nur Erzählerin – die neue Verknüpfung wird ausdrücklich bestätigt
  await page.getByTestId('link-required').getByRole('button', { name: 'Verknüpfen und zuordnen' }).click()
  await saved()
  await page.getByTestId('mode-select').selectOption('one_to_one')
  const dlg = page.getByTestId('mode-conflict-dialog')
  await expect(dlg.getByTestId('mode-conflicts')).toContainText('Anna')
  await shot(page, 'editor-4-konflikt')
  await dlg.getByRole('button', { name: /^Zur Stelle/ }).first().click()
  await expect(dlg).toBeHidden()
  await expect(page.getByTestId('mode-select')).toHaveValue('separate')
})

test('Offene Stellen bestätigen, dann ohne Sprechererkennung zu Stimmen und Skript', async () => {
  const confirm = page.getByRole('button', { name: 'Sprecher bestätigen' })
  await expect(page.getByTestId('open-passages')).toContainText('noch offen')
  await confirm.click()
  await expect(page.getByTestId('confirm-open')).toBeVisible()
  await page.getByTestId('confirm-open').getByRole('button', { name: 'Weiter zuordnen' }).click()

  // Rest beider Folgen als durchgehenden Bereich zuordnen
  for (const i of [0, 1]) {
    await page.getByTestId('editor-source').selectOption(sources[i].id)
    await expect(blocks().first()).toBeVisible()
    const open = (await segs(i)).flatMap((s, k) => (s.speaker_id ? [] : [k]))
    await blocks().nth(open[0]).click()
    for (let k = open[0]; k < open[open.length - 1]; k++) await page.keyboard.press('Shift+ArrowRight')
    await page.keyboard.press('1')
    await expect.poll(async () => (await segs(i)).filter((s) => !s.speaker_id || !s.role_id).length).toBe(0)
  }
  await expect(page.getByTestId('open-passages')).toHaveCount(0)
  // Ohne gewählte Ansicht öffnet ein rein manuelles Projekt wieder den Editor
  await page.goto(`/projekte/${projectId}/schritt/sprecher`)
  await expect(page.getByTestId('editor-tracks')).toBeVisible()
  await confirm.click()
  await expect(page).toHaveURL(/\/schritt\/stimmen$/)
  await expect(page.getByTestId('role-voice-card')).toHaveCount(2)
  const jobs = await api.get<Array<{ kind: string }>>(`/api/jobs?project_id=${projectId}`)
  expect(jobs.filter((j) => j.kind === 'diarize')).toHaveLength(0)
  // Skriptimport aus den (freigegebenen) Transkripten: Rollen stammen aus der Handarbeit
  for (const s of sources) await api.post(`/api/sources/${s.id}/transcript/approve`)
  await api.post(`/api/projects/${projectId}/script/versions`, { mode: 'transcript' })
})

test('Automatische Vorschläge ergänzen die Handarbeit und bleiben korrigierbar', async () => {
  const before = await segs()
  await page.goto(`/projekte/${projectId}/schritt/sprecher?ansicht=zeitleiste&folge=${sources[0].id}`)
  // Zwei Stellen leeren, damit die Erkennung etwas vorzuschlagen hat
  await blocks().nth(0).click()
  await page.getByTestId('clear-assignment').click()
  await expect.poll(async () => (await segs())[0].speaker_id).toBeNull()
  await page.getByRole('button', { name: 'Automatisch erkennen' }).click()
  const dlg = page.getByTestId('rediarize-dialog')
  await expect(dlg.getByTestId('rediarize-preview')).toBeVisible()
  await dlg.getByTestId('reopen-empty').click()
  await dlg.getByRole('button', { name: 'Erkennen', exact: true }).click()
  await expect(dlg).toBeHidden()
  await expect.poll(async () => (await segs())[0].speaker_id, { timeout: 120_000 }).not.toBeNull()
  await api.idle(projectId)
  const after = await segs()
  expect(after[0].manual).toBe(false)
  for (let i = 1; i < before.length; i++) expect(after[i].speaker_id).toBe(before[i].speaker_id)

  await expect(page.locator('[data-testid="assignment-speaker"]').first()).toHaveAttribute('data-state', 'auto')
  await blocks().nth(0).click()
  await page.getByTestId('pick-speaker').selectOption({ label: 'Berta' })
  await page.getByTestId('pick-role').selectOption({ label: 'Lena' })
  await page.getByTestId('assign').click()
  await expect(page.locator('[data-testid="assignment-speaker"]').first()).toHaveAttribute('data-state', 'manual')
  await shot(page, 'editor-5-automatik')
})
