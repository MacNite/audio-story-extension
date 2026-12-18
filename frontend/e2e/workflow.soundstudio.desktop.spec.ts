import { expect, test, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, login, shot } from './helpers'

/**
 * Hörspiel-Soundstudio über die Oberfläche (Desktop), gegen den Test-Stack im Testmodus:
 * Freesound und Openverse sind dort ein lokaler Mock (`HOERWERK_SOUND_TEST_BASE`, scripts/fake_sound_providers.py)
 * mit einem reinen Testschlüssel; die Geräuschplanung läuft über die lokale Test-Text-KI. Es verlässt keine
 * Anfrage das Testnetz.
 *
 * Nutzt das Projekt aus workflow.desktop.spec.ts (freigegebenes Skript, fertige Produktion) und stellt zum
 * Schluss den Ausgangszustand wieder her (Soundstudio aus, Online-Freigabe widerrufen, „Nur lokal“), damit der
 * mobile Ablauf und die Text-KI-Tests unverändert bleiben.
 */
test.describe.configure({ mode: 'serial' })

let page: Page
let api: Api
let projectId = ''

interface Overview {
  settings: { enabled: boolean; automation: string; online_consent_at: string | null }
  plan: { id: string; status: string; events: Array<{ id: string; state: string; library_asset_id: string | null }> } | null
}

/** Kleines synthetisches Testgeräusch (abklingender Sinuston, 16 Bit mono) – keine fremden Inhalte. */
function wav(seconds: number, freq: number): Buffer {
  const rate = 22050
  const n = Math.round(rate * seconds)
  const buf = Buffer.alloc(44 + n * 2)
  buf.write('RIFF', 0)
  buf.writeUInt32LE(36 + n * 2, 4)
  buf.write('WAVE', 8)
  buf.write('fmt ', 12)
  buf.writeUInt32LE(16, 16)
  buf.writeUInt16LE(1, 20)
  buf.writeUInt16LE(1, 22)
  buf.writeUInt32LE(rate, 24)
  buf.writeUInt32LE(rate * 2, 28)
  buf.writeUInt16LE(2, 32)
  buf.writeUInt16LE(16, 34)
  buf.write('data', 36)
  buf.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i++) {
    const t = i / rate
    buf.writeInt16LE(Math.round(9000 * Math.exp(-4 * t) * Math.sin(2 * Math.PI * freq * t)), 44 + i * 2)
  }
  return buf
}

async function overview(): Promise<Overview> {
  return api.get<Overview>(`/api/projects/${projectId}/sound`)
}

async function openSoundStep(): Promise<void> {
  await page.goto(`/projekte/${projectId}/schritt/soundstudio`)
  await expect(page.getByRole('heading', { level: 1, name: 'Soundstudio' })).toBeVisible()
}

async function restore(): Promise<void> {
  if (!projectId) return
  const ov = await overview()
  if (ov.settings.online_consent_at) await api.del(`/api/projects/${projectId}/sound/online-consent`)
  await api.put(`/api/projects/${projectId}/sound/settings`, { enabled: false })
  await api.put('/api/sound/config', { mode: 'local' })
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
  try {
    await restore()
  } finally {
    await page?.close()
  }
})

test('Neues Projekt: Projekttyp Hörspiel mit Optionen', async () => {
  await page.goto('/projekte')
  await page.getByRole('button', { name: 'Neues Projekt' }).click()
  const dialog = page.getByRole('dialog', { name: 'Neues Projekt' })
  const kind = dialog.getByRole('radiogroup', { name: 'Projekttyp' })
  await expect(kind.getByRole('radio', { name: 'Hörbuch' })).toHaveAttribute('aria-checked', 'true')
  await expect(dialog.getByTestId('radio-options')).toHaveCount(0)
  await kind.getByRole('radio', { name: 'Hörspiel' }).click()
  await expect(dialog.getByTestId('kind-help')).toContainText(/Geräusch/)
  await expect(dialog.getByTestId('radio-options')).toBeVisible()
  await shot(page, '07-projekttyp')
  await dialog.getByRole('button', { name: 'Abbrechen' }).click()
  await expect(dialog).toBeHidden()
})

test('Einrichtung: Betriebsart Hybrid, Schlüssel nur serverseitig, Verbindungstest gegen den Mock', async () => {
  await page.goto('/einrichtung#soundstudio')
  await expect(page.getByTestId('sound-setup')).toBeVisible()
  await page.getByRole('radiogroup', { name: 'Betriebsart' }).getByRole('radio', { name: 'Hybrid' }).click()
  await expect(page.getByTestId('sound-mode-help')).toContainText('lokale Bibliothek')
  const fs = page.getByTestId('freesound-card')
  // Testschlüssel kommt aus der Umgebung des Servers und wird nie an den Browser gegeben
  await expect(fs.getByTestId('fs-key-source')).toContainText('Umgebungsvariable')
  await expect(page.getByText(process.env.E2E_FREESOUND_KEY ?? 'test-freesound-key')).toHaveCount(0)
  await fs.getByTestId('fs-test').click()
  await expect(fs.getByText('Verbindung erfolgreich')).toBeVisible()
  await shot(page, '08-einrichtung-soundstudio')
})

test('Soundstudio einschalten, Automatisierung wählen und Online-Suche ausdrücklich freigeben', async () => {
  await openSoundStep()
  await expect(page.getByTestId('sound-optional')).toBeVisible()
  await page.getByTestId('enable-sound').click()
  await expect(page.getByTestId('sound-auto')).toBeVisible()
  await expect(page.getByTestId('online-state')).toBeVisible()

  await page.getByTestId('tab-einstellungen').click()
  const settings = page.getByTestId('sound-settings')
  await settings.getByRole('radiogroup', { name: 'Automatisierungsstufe' }).getByRole('radio', { name: 'Automatisch' }).click()
  await expect.poll(async () => (await overview()).settings.automation).toBe('automatic')

  const consent = page.getByTestId('online-consent')
  await expect(consent.getByTestId('transfer-notice')).toContainText(/suchbegriffe/i)
  await expect(consent.getByTestId('transfer-notice')).toContainText(/Nicht übertragen werden/)
  await consent.getByTestId('grant-online').click()
  const confirm = page.getByTestId('confirm-online')
  await expect(confirm).toContainText(/suchbegriffe/i)
  await confirm.getByRole('button', { name: 'Freigeben' }).click()
  await expect(consent.getByTestId('revoke-online')).toBeVisible()
  await shot(page, '09-soundstudio-einstellungen')
})

test('Hörspiel automatisch vertonen: Plan, Suche und sichere Übernahme', async () => {
  await page.getByTestId('tab-regie').click()
  await page.getByTestId('sound-autopilot').click()
  await expect(page.getByTestId('sound-event').first()).toBeVisible({ timeout: 90_000 })
  await api.idle(projectId)
  await expect(page.getByTestId('analysis-progress')).toHaveText(/(\d+) von \1/)

  // Falls die Automatik nichts sicher übernehmen konnte: besten zulässigen Treffer für alle übernehmen
  let plan = (await overview()).plan
  if (!plan?.events.some((e) => e.state === 'assigned')) {
    await page.getByTestId('select-all-events').click()
    await page.getByTestId('bulk-menu').click()
    await page.getByRole('menuitem', { name: 'Besten zulässigen Treffer übernehmen' }).click()
    await api.idle(projectId)
  }
  await expect(page.locator('[data-testid="sound-event"][data-state="assigned"]').first()).toBeVisible({ timeout: 60_000 })
  plan = (await overview()).plan
  expect(plan?.events.some((e) => e.library_asset_id)).toBeTruthy()
  await shot(page, '10-geraeuschregie')

  // Ereignis im Formular: Zeitpunkt, Klang und Kandidaten mit Lizenz
  const first = page.locator('[data-testid="sound-event"][data-state="assigned"]').first()
  await first.getByTestId('event-title').click()
  const editor = page.getByTestId('event-editor')
  await expect(editor).toBeVisible()
  await expect(editor.getByTestId('assigned-asset')).toBeVisible()
  await editor.getByTestId('search-event').click()
  await expect(editor.getByTestId('search-summary')).toBeVisible({ timeout: 30_000 })
  await expect(editor.getByTestId('candidate').first()).toBeVisible()
  await editor.getByRole('button', { name: 'Abbrechen' }).click()
  await expect(editor).toBeHidden()
})

test('Eigenes Geräusch hochladen: Rechtebestätigung ist Pflicht', async () => {
  await page.getByTestId('tab-bibliothek').click()
  const lib = page.getByTestId('sound-library')
  // Der Autopilot hat bereits Dateien importiert: erst zählen, wenn die Liste geladen ist
  await expect(lib.getByTestId('library-list')).toBeVisible()
  const before = await lib.getByTestId('library-item').count()
  expect(before).toBeGreaterThan(0)
  await lib.getByTestId('open-upload').click()
  const dlg = page.getByTestId('upload-dialog')
  await dlg.getByTestId('upload-file').setInputFiles({ name: 'klopfen-ui-test.wav', mimeType: 'audio/wav', buffer: wav(0.7, 610) })
  await dlg.getByTestId('upload-license').selectOption('own')
  await expect(dlg.getByTestId('upload-submit')).toBeDisabled()
  await dlg.getByTestId('upload-rights').click()
  await dlg.getByTestId('upload-submit').click()
  await expect(dlg).toBeHidden()
  await expect(lib.getByTestId('library-item')).toHaveCount(before + 1)
  await expect(lib.locator('[data-testid="library-item"][data-provider="upload"]').first()).toBeVisible()
  await shot(page, '11-bibliothek')
})

test('Zeitleiste: Ereignis per Tastatur verschieben, Szenenvorschau mit tatsächlichen Zeiten', async () => {
  await page.getByTestId('tab-zeitleiste').click()
  const tl = page.getByTestId('sound-timeline')
  await expect(tl.getByTestId('timeline-estimated')).toBeVisible({ timeout: 30_000 })
  const event = tl.getByTestId('timeline-event').first()
  await expect(event).toBeVisible()
  const id = await event.getAttribute('data-event-id')
  const offsetOf = async () => {
    const plan = (await overview()).plan
    const ev = plan?.events.find((e) => e.id === id) as unknown as { offset_ms: number; absolute_ms: number | null } | undefined
    return ev ? ev.offset_ms + (ev.absolute_ms ?? 0) : null
  }
  const before = await offsetOf()
  await event.focus()
  await expect(tl.getByTestId('timeline-quickform')).toBeVisible()
  await page.keyboard.press('ArrowRight')
  await expect.poll(offsetOf).toBe((before ?? 0) + 100)

  await tl.getByTestId('lane-solo-fx').click()
  await expect(tl.getByTestId('lane-solo-fx')).toHaveAttribute('aria-pressed', 'true')
  await tl.getByTestId('lane-solo-fx').click()

  await tl.getByTestId('make-scene-preview').click()
  await expect(tl.getByTestId('timeline-actual')).toBeVisible({ timeout: 120_000 })
  await api.idle(projectId)
  const [mixDl] = await Promise.all([page.waitForEvent('download'), tl.getByTestId('timeline-download').click()])
  expect(mixDl.suggestedFilename()).toMatch(/^Szenenvorschau mix .+\.mp3$/)
  await tl.getByTestId('timeline-play').click()
  await expect(tl.getByTestId('playhead')).toBeVisible()
  await shot(page, '12-zeitleiste')
  await tl.getByTestId('timeline-play').click()
})

test('Freigabe und Produktion mit Geräuschen, Credits nur für verwendete Dateien', async () => {
  // Vor der Freigabe ist die Produktion an die Geräuschregie gebunden
  await page.goto(`/projekte/${projectId}/schritt/produktion`)
  await expect(page.getByTestId('sound-not-ready')).toBeVisible()
  await expect(page.getByTestId('start-production')).toBeDisabled()
  await page.getByTestId('without-sound').check()
  await expect(page.getByTestId('start-production')).toBeEnabled()
  await page.getByTestId('without-sound').uncheck()

  await openSoundStep()
  await page.getByTestId('tab-regie').click()
  const approval = page.getByTestId('sound-approval')
  // Stufe „Automatisch“ mit „vor Übernahme bestätigen“: automatische Übernahmen blockieren die Freigabe,
  // bis ein Mensch sie (nach dem Anhören) bestätigt
  await expect(approval.getByTestId('blocking-problems')).toContainText('automatisch übernommen')
  await expect(approval.getByTestId('approve-plan')).toBeDisabled()
  await approval.getByTestId('confirm-auto').click()
  await expect(approval.getByTestId('confirm-auto')).toHaveCount(0)
  await approval.getByTestId('review-plan').click()
  await expect(approval.getByTestId('plan-status')).toHaveAttribute('data-status', 'reviewed')
  await approval.getByTestId('approve-plan').click()
  const skip = page.getByTestId('confirm-skip')
  if (await skip.isVisible().catch(() => false)) await skip.getByRole('button', { name: 'Überspringen und freigeben' }).click()
  await expect(approval.getByTestId('plan-status')).toHaveAttribute('data-status', 'approved')
  await shot(page, '13-freigabe')

  await page.getByTestId('sound-to-production').click()
  await expect(page).toHaveURL(/\/schritt\/produktion$/)
  await expect(page.getByTestId('sound-ready')).toBeVisible()
  await page.getByTestId('start-production').click()
  const confirm = page.getByTestId('confirm-production')
  await expect(confirm.getByTestId('confirm-sound')).toContainText('Vertonungsplan')
  await confirm.getByRole('button', { name: 'Hörbuch erzeugen' }).click()
  const card = page.getByTestId('production-card').first()
  await expect(card).toContainText('mit Vertonungsplan')
  await expect(card).toHaveAttribute('data-status', 'done', { timeout: 300_000 })
  const rows = card.getByTestId('export-row')
  for (const kind of ['m4b', 'mp3_full', 'wav_master', 'credits_txt', 'credits_json', 'licenses_md', 'licenses_html']) {
    await expect(rows.and(page.locator(`[data-kind="${kind}"]`))).toHaveCount(1)
  }
  // Begleitdokumente lassen sich herunterladen, aber nicht abspielen
  const credits = rows.and(page.locator('[data-kind="credits_json"]'))
  await expect(credits.getByRole('button', { name: /abspielen$/ })).toHaveCount(0)
  const href = await credits.getByRole('link', { name: 'Herunterladen' }).getAttribute('href')
  const body = (await (await page.request.get(href!)).json()) as { sounds: Array<{ asset_id: string }> }
  const used = new Set(((await overview()).plan?.events ?? []).filter((e) => e.state === 'assigned').map((e) => e.library_asset_id))
  expect(body.sounds.length).toBeGreaterThan(0)
  for (const s of body.sounds) expect(used.has(s.asset_id)).toBeTruthy()
  await shot(page, '14-produktion-hoerspiel')
  await api.idle(projectId)
})
