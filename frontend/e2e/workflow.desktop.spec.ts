import { expect, test, type Page } from '@playwright/test'
import { Api, PROJECT_TITLE, audio, login, projectIdFrom, shot } from './helpers'

/**
 * Gesamtablauf über die Oberfläche (Desktop): alle Pflichtschritte eines Hörbuchprojekts (ohne das optionale
 * Soundstudio) mit den synthetischen Testquellen.
 * Die Tests bauen aufeinander auf und teilen sich eine Seite.
 */
test.describe.configure({ mode: 'serial' })

let page: Page
let api: Api
let projectId = ''

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage()
  api = new Api(page)
})

test.afterAll(async () => {
  await page?.close()
})

test('Anmeldung, Testmodus-Hinweis und Fehlermeldung', async () => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/anmelden/)
  await page.getByLabel('Benutzername').fill('admin')
  await page.getByLabel('Passwort').fill('falsches-passwort-123')
  await page.getByRole('button', { name: 'Anmelden' }).click()
  await expect(page.getByRole('alert').first()).toBeVisible()
  await login(page)
  await expect(page.getByTestId('test-mode-banner')).toBeVisible()
  await shot(page, '00-projekte')
})

test('Schritt 1: Projekt anlegen, Quellen hochladen, Rechte bestätigen', async () => {
  // Ältere Läufe aufräumen, damit der Projekttitel eindeutig bleibt
  const old = await api.get<Array<{ id: string; title: string }>>('/api/projects')
  for (const p of old.filter((p) => p.title === PROJECT_TITLE)) {
    await page.request.delete(`/api/projects/${p.id}`, {
      headers: { 'X-CSRF-Token': (await page.context().cookies()).find((c) => c.name === 'hoerwerk_csrf')?.value ?? '' },
    })
  }

  await page.getByRole('button', { name: 'Neues Projekt' }).click()
  const dialog = page.getByRole('dialog', { name: 'Neues Projekt' })
  await dialog.getByLabel('Titel').fill(PROJECT_TITLE)
  await dialog.getByLabel('Beschreibung (optional)').fill('Automatischer Oberflächentest mit synthetischen Stimmen')
  await dialog.getByRole('button', { name: 'Projekt anlegen' }).click()
  await expect(page).toHaveURL(/\/schritt\/quellen$/)
  projectId = projectIdFrom(page)
  await expect(page.getByTestId('project-title')).toHaveText(PROJECT_TITLE)

  // Nicht unterstützte Datei wird schon im Browser abgewiesen
  await page.getByTestId('file-input').setInputFiles({ name: 'notizen.txt', mimeType: 'text/plain', buffer: Buffer.from('kein Audio') })
  await expect(page.getByText('Nicht unterstützt: notizen.txt', { exact: true })).toBeVisible()

  await page.getByTestId('file-input').setInputFiles([audio('buch-a-leuchtturm.m4b'), audio('buch-b-nebel.mp3')])
  await expect(page.getByTestId('source-card')).toHaveCount(2, { timeout: 60_000 })
  await api.idle(projectId)

  const start = page.getByRole('button', { name: 'Transkription starten' })
  await expect(start).toBeDisabled()
  await expect(page.getByTestId('block-reason')).toContainText('Nutzungsrechte fehlen')
  await page.getByText('2 Kapitel').click()
  await expect(page.getByTestId('source-chapters').filter({ hasText: 'Das Logbuch' })).toBeVisible()
  await expect(page.getByTestId('live-indicator')).toHaveAttribute('data-mode', 'live')

  const rights = page.getByTestId(/^rights-/)
  await expect(rights).toHaveCount(2)
  for (const box of await rights.all()) {
    await box.click()
    await expect(box).toHaveAttribute('data-state', 'checked')
  }
  // Art der Quellen: Kapitel eines Werks, übersteht das Neuladen, zurück auf getrennte Werke
  const chaptersMode = page.getByRole('radio', { name: 'Kapitel desselben Hörbuchs' })
  await chaptersMode.check()
  await expect(page.getByTestId('source-mode-help')).toContainText('Erzählreihenfolge')
  await expect.poll(async () => (await api.get<{ source_mode: string }>(`/api/projects/${projectId}`)).source_mode).toBe('same_book_chapters')
  await page.reload()
  await expect(chaptersMode).toBeChecked()
  await shot(page, '01-quellen')
  await page.getByRole('radio', { name: 'Mehrere Hörbücher' }).check()
  await expect.poll(async () => (await api.get<{ source_mode: string }>(`/api/projects/${projectId}`)).source_mode).toBe('separate_books')
  await expect(start).toBeEnabled()
  await start.click()
  await expect(page).toHaveURL(/\/schritt\/transkript$/)
})

test('Schritt 2: Transkript suchen, korrigieren und freigeben', async () => {
  await expect(page.getByRole('heading', { level: 1, name: 'Transkript' })).toBeVisible()
  await api.idle(projectId)
  const tabs = page.getByTestId('transcript-source-tab')
  await expect(tabs).toHaveCount(2)

  // Suche über alle Transkripte
  await page.getByLabel('In allen Transkripten suchen').fill('Logbuch')
  const results = page.getByTestId('search-results')
  await expect(results.getByRole('button').first()).toBeVisible()
  await results.getByRole('button').first().click()
  await page.getByLabel('Suche leeren').click()

  // Satzkorrektur: ersten Abschnitt bearbeiten, wird automatisch gespeichert
  await tabs.first().click()
  const transcript = page.getByTestId('source-transcript')
  const first = transcript.getByTestId('segment').first()
  await first.getByRole('button', { name: 'Abschnitt bearbeiten' }).click()
  const editor = first.getByTestId('segment-editor')
  await editor.fill('Als Lena an einem stürmischen Morgen in Sandvik ankam, lag der alte Leuchtturm noch im Nebel.')
  await first.getByRole('button', { name: 'Fertig' }).click()
  await expect(first).toContainText('stürmischen')
  await expect(first.getByText('Bearbeitet')).toBeVisible()
  await shot(page, '02-transkript')

  // Rückgängig und wieder korrigieren (Rückgängig-Stapel)
  await transcript.getByRole('button', { name: /^Rückgängig/ }).click()
  await expect(first).toContainText('windigen')

  // Beide Quellen freigeben (unsichere Stellen werden bestätigt)
  for (let i = 0; i < 2; i++) {
    await tabs.nth(i).click()
    await page.getByTestId('approve-transcript').click()
    const ask = page.getByRole('alertdialog', { name: 'Trotz unsicherer Stellen freigeben?' })
    const done = page.getByText('Transkript freigegeben.')
    await expect(ask.or(done)).toBeVisible()
    if (await ask.isVisible()) await ask.getByRole('button', { name: 'Freigeben' }).click()
    await expect(done).toBeVisible()
  }

  await page.getByRole('button', { name: 'Sprecher erkennen' }).click()
  await expect(page).toHaveURL(/\/schritt\/sprecher$/)
})

test('Schritt 3: Sprecher zusammenführen, korrigieren und Rollen bestätigen', async () => {
  await api.idle(projectId)
  // Erste Ansicht: die wenigen Entscheidungen mit der größten Wirkung
  await expect(page.getByTestId('source-analysis')).toBeVisible()
  const pair = page.locator('[data-testid="review-item"][data-kind="cross"]').first()
  await expect(pair).toBeVisible()
  await shot(page, '03a-pruefen')

  // Gleiche Erzählerstimme in beiden Büchern: vergleichen, zusammenführen, zurücknehmen, erneut
  const mergePair = async () => {
    const n = await page.locator('[data-testid="review-item"][data-kind="cross"]').count()
    await pair.getByRole('button', { name: 'Vergleichen' }).click()
    const cmp = page.getByTestId('compare-dialog')
    await cmp.getByRole('button', { name: /^A anhören/ }).click()
    await cmp.getByRole('button', { name: 'Gleiche Stimme – zusammenführen' }).click()
    await expect(page.locator('[data-testid="review-item"][data-kind="cross"]')).toHaveCount(n - 1)
    if (await cmp.isVisible()) await cmp.getByRole('button', { name: 'Schließen' }).click()
    return n
  }
  const pairs = await mergePair()
  await page.getByTestId('speaker-undo').click()
  await expect(page.locator('[data-testid="review-item"][data-kind="cross"]')).toHaveCount(pairs)
  for (let i = 0; i < pairs; i++) await mergePair()

  // Zeitleiste: mit der Tastatur wählen, zwei Abschnitte markieren
  await page.getByTestId('tab-zeitleiste').click()
  const list = page.getByTestId('speaker-timeline').getByRole('listbox')
  await expect(page.getByTestId('timeline-segment').first()).toBeVisible()
  await list.focus()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('Space')
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('Space')
  await expect(page.getByTestId('timeline-selection')).toContainText('2 markiert')
  await shot(page, '03b-zeitleiste')
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('timeline-selection')).toHaveCount(0)

  // Vorschau der Neuanalyse: zeigt, was erhalten bleibt, und ändert nichts
  await page.getByRole('button', { name: 'Neu erkennen' }).click()
  const re = page.getByTestId('rediarize-dialog')
  await expect(re.getByTestId('rediarize-preview')).toContainText('Bleibt erhalten')
  await re.getByTestId('expected-speakers').fill('abc')
  await expect(re.getByRole('button', { name: 'Neu erkennen' })).toBeDisabled()
  await re.getByRole('button', { name: 'Abbrechen' }).click()

  await page.getByTestId('tab-besetzung').click()
  await expect(page.getByTestId('cast-row').first()).toBeVisible()
  await shot(page, '03c-besetzung')
  await page.getByTestId('tab-sprecher').click()
  await expect(page.getByTestId('speaker-card').first()).toBeVisible()

  // Sprecherkorrektur: einen Abschnitt einem anderen Sprecher zuordnen
  const card = page.getByTestId('speaker-card').first()
  await card.getByRole('button', { name: 'Abschnitte prüfen & zuordnen' }).click()
  const dlg = page.getByTestId('speaker-segments-dialog')
  await dlg.getByTestId('speaker-segment').last().getByRole('checkbox').click()
  await dlg.getByLabel('Anderem Sprecher zuordnen').selectOption({ index: 1 })
  await dlg.getByRole('button', { name: 'Zuordnen' }).click()
  await expect(page.getByText('1 Abschnitt neu zugeordnet', { exact: true })).toBeVisible()
  await dlg.getByRole('button', { name: 'Schließen' }).click()
  await expect(dlg).toBeHidden()

  // Rollennamen vom (Test-)Sprachmodell vorschlagen lassen und bestätigen
  await expect(page.getByRole('button', { name: 'Sprecher bestätigen' })).toBeDisabled()
  await page.getByRole('button', { name: 'Rollennamen vorschlagen' }).click()
  await api.idle(projectId)
  await page.getByRole('button', { name: 'Alle Vorschläge übernehmen' }).click()
  await expect(page.locator('[data-testid="role-card"]:not([data-confirmed])')).toHaveCount(0)
  expect(await page.getByTestId('role-card').count()).toBeGreaterThanOrEqual(2)
  // Sprecherzuordnung: eingeklappt, je Rolle unabhängig, auch nach dem Neuladen
  const roleCard = (n: string) => page.locator(`[data-testid="role-card"][data-role-name="${n}"]`)
  const picker = roleCard('Lena').getByTestId('speaker-picker-toggle')
  const before = await picker.innerText()
  await expect(page.locator('[data-testid="speaker-picker-toggle"][aria-expanded="true"]')).toHaveCount(0)
  await picker.press('Enter')
  await expect(page.locator('[data-testid="speaker-picker-toggle"][aria-expanded="true"]')).toHaveCount(1)
  const extra = roleCard('Lena').getByRole('checkbox', { checked: false }).first()
  const extraId = await extra.getAttribute('id')
  await extra.click()
  await expect(picker).toContainText('+1')
  await expect(picker).toHaveAttribute('aria-expanded', 'true')
  await roleCard('Lena').locator(`[id="${extraId}"]`).click()
  await expect(page.getByTestId('save-status')).toContainText('Gespeichert')
  await page.reload()
  await expect(roleCard('Lena').getByTestId('speaker-picker-toggle')).toHaveText(before, { useInnerText: true })
  await expect(page.locator('[data-testid="speaker-picker-toggle"][aria-expanded="true"]')).toHaveCount(0)
  await shot(page, '03-sprecher')
  await page.getByRole('button', { name: 'Sprecher bestätigen' }).click()
  await expect(page).toHaveURL(/\/schritt\/stimmen$/)
})

test('Schritt 4: Referenzstimmen aus den Hörproben, Ablehnung und Widerruf der Berechtigung', async () => {
  await api.idle(projectId)
  const card = (name: string) => page.locator(`[data-testid="role-voice-card"][data-role-name="${name}"]`)
  await expect(page.getByTestId('role-voice-card')).toHaveCount(3)
  await expect(page.getByRole('button', { name: 'Stimmen übernehmen' })).toBeDisabled()

  // Alle drei Rollen haben Hörproben aus Schritt 3: Die Stimme entsteht verbindlich daraus
  const consent = page.getByTestId('consent-dialog')
  for (const name of ['Lena', 'Kapitän']) {
    const c = card(name)
    const proposal = c.getByTestId('basis-card')
    await expect(proposal).toHaveAttribute('data-state', 'Vorgeschlagen')
    await expect(c.getByTestId('choose-design')).toHaveCount(0)
    await expect(c.getByTestId('choose-standard')).toHaveCount(0)
    await c.getByTestId('choose-reference').click()
    await c.getByRole('button', { name: 'Berechtigung prüfen …' }).click()
    await consent.getByTestId('consent-checkbox').click()
    await consent.getByRole('button', { name: 'Berechtigung bestätigen' }).click()
    await expect(c.getByTestId('consent-active')).toBeVisible()
    await c.getByTestId('reference-clip').filter({ hasText: 'Vorgeschlagen' }).getByRole('button', { name: 'Als Referenz verwenden' }).click()
    await expect(c.getByTestId('basis-card')).toHaveAttribute('data-state', 'Gewählt – noch zu bestätigen (Version 1)')
    await c.getByRole('button', { name: 'Version 1 bestätigen' }).click()
    await expect(c.getByTestId('basis-card')).toHaveAttribute('data-state', 'Aktuell bestätigt (Version 1)')
  }
  // Nach dem Neuladen ist die aktive Hörprobe weiterhin eindeutig
  const used = await card('Lena').getByTestId('basis-card').innerText()
  await page.reload()
  await expect(card('Lena').getByTestId('basis-card')).toHaveText(used, { useInnerText: true })
  await expect(card('Lena').getByTestId('reference-clip').filter({ hasText: 'Aktiv (Version 1)' })).toHaveCount(1)

  // Erzähler: Referenzstimme – zuerst Berechtigung ablehnen
  const erz = card('Erzähler')
  await erz.getByTestId('choose-reference').click()
  const useClip = erz.getByTestId('reference-clip').first().getByRole('button', { name: 'Als Referenz verwenden' })
  await expect(useClip).toBeDisabled()
  await erz.getByRole('button', { name: 'Berechtigung prüfen …' }).click()
  await expect(consent.getByTestId('consent-statement')).not.toBeEmpty()
  await expect(consent.getByRole('button', { name: 'Berechtigung bestätigen' })).toBeDisabled()
  await consent.getByRole('button', { name: 'Ablehnen' }).click()
  await expect(erz.getByTestId('consent-refused')).toBeVisible()
  await expect(useClip).toBeDisabled()

  // … dann ausdrücklich bestätigen, Referenz wählen, Testsatz erzeugen
  await erz.getByRole('button', { name: 'Doch bestätigen …' }).click()
  await consent.getByTestId('consent-checkbox').click()
  await consent.getByRole('button', { name: 'Berechtigung bestätigen' }).click()
  await expect(erz.getByTestId('consent-active')).toBeVisible()
  await useClip.click()
  await expect(erz.getByTestId('voice-version')).toHaveCount(1)
  await erz.getByRole('button', { name: 'Testsatz erzeugen' }).click()
  await expect(erz.getByTestId('play-test-result')).toBeVisible({ timeout: 60_000 })
  // Jede Hörprobe im Player lässt sich herunterladen – Dateiname vom Server, kein Inhalt in der URL
  await erz.getByTestId('play-test-result').click()
  const dlLink = page.getByTestId('player-download')
  await expect(dlLink).toHaveAttribute('href', /\/api\/media\/jobs\/[^/]+\/result\?download=1$/)
  const [testDl] = await Promise.all([page.waitForEvent('download'), dlLink.click()])
  expect(testDl.suggestedFilename()).toMatch(/^Testsatz .+\.wav$/)
  await page.getByTestId('player').getByRole('button', { name: 'Player schließen' }).click()
  await erz.getByRole('button', { name: 'Version 1 bestätigen' }).click()
  await expect(erz.getByText('Version 1 bestätigt')).toBeVisible()
  await shot(page, '04-stimmen')

  // Widerruf sperrt die Stimme, erneute Bestätigung gibt sie mit neuer Version frei
  await erz.getByRole('button', { name: 'Berechtigung widerrufen' }).click()
  await page.getByTestId('revoke-dialog').getByRole('button', { name: 'Widerrufen und sperren' }).click()
  await expect(erz.getByTestId('consent-revoked')).toBeVisible()
  await expect(erz.getByText('Gesperrt', { exact: true })).toBeVisible()
  await expect(page.getByTestId('block-reason')).toContainText('Erzähler: Stimme gesperrt')
  await erz.getByRole('button', { name: 'Berechtigung neu bestätigen' }).click()
  await consent.getByTestId('consent-checkbox').click()
  await consent.getByRole('button', { name: 'Berechtigung bestätigen' }).click()
  await expect(erz.getByTestId('consent-active')).toBeVisible()
  await expect(erz.getByText(/Version 2 bestätigt/)).toBeVisible()

  await page.getByRole('button', { name: 'Stimmen übernehmen' }).click()
  await expect(page).toHaveURL(/\/schritt\/skript$/)
})

test('Schritt 5: Serienbibel, Handlungsplan, Szenen, Regie und Freigabe', async () => {
  await api.idle(projectId)
  const rolesOf = async () => (await api.get<{ roles: { id: string }[] }>(`/api/projects/${projectId}/speakers`)).roles.map((r) => r.id).sort()
  const rolesBefore = await rolesOf()

  // Nur vorhandene Rollen: gilt für Bibel und Skript, übersteht das Neuladen
  const limit = page.getByRole('switch', { name: 'Nur vorhandene Rollen verwenden' })
  await expect(limit).not.toBeChecked()
  await limit.click()
  await expect(limit).toBeChecked()
  await expect.poll(async () => (await api.get<{ existing_roles_only: boolean }>(`/api/projects/${projectId}`)).existing_roles_only).toBe(true)
  await page.reload()
  await expect(limit).toBeChecked()
  await expect(page.getByTestId('role-limit-roles')).toContainText('3 bestätigte Rollen')

  // Serienbibel aus den freigegebenen Transkripten
  await page.getByRole('tab', { name: /Serienbibel/ }).click()
  const bible = page.getByTestId('bible-view')
  await bible.getByRole('button', { name: 'Serienbibel erzeugen' }).click()
  await expect(bible.getByRole('button', { name: 'Bearbeiten' })).toBeVisible({ timeout: 60_000 })

  await expect(bible.getByTestId('role-limit-note')).toContainText('Lena')
  await expect(bible.getByTestId('bible-stale')).toHaveCount(0)

  // Neue Fassung aus Vorlage → Handlungsplan → Szenen
  await page.getByRole('tab', { name: /Fassung/ }).click()
  const form = page.getByTestId('new-version-form')
  await form.getByTestId('template-plot').fill('Lena findet heraus, warum das Licht ausgeht, und hilft dem Kapitän in einer Sturmnacht.')
  await form.getByLabel('Ziellänge (Minuten)').fill('2')
  await form.getByLabel('Kapitel', { exact: true }).fill('2')
  await form.getByRole('button', { name: 'Fassung anlegen' }).click()
  await page.getByTestId('generate-outline').click()
  await expect(page.getByTestId('chapter-tab').first()).toBeVisible({ timeout: 60_000 })
  await api.idle(projectId)
  await page.getByTestId('generate-scenes').click()
  await expect(page.getByTestId('script-block').first()).toBeVisible({ timeout: 60_000 })
  await api.idle(projectId)

  // Keine neue Rolle durch Bibel, Plan oder Szenen
  expect(await rolesOf()).toEqual(rolesBefore)
  await shot(page, '05a-rollenvorgabe')

  // Freigabesperre: Regie in eckigen Klammern im gesprochenen Text
  const text = page.getByTestId('script-block').first().getByTestId('block-text')
  const original = await text.inputValue()
  await text.fill(`[flüsternd] ${original}`)
  await text.blur()
  await expect(page.getByTestId('approve-blockers')).toContainText('Klammer')
  await expect(page.getByTestId('approve-script')).toBeDisabled()

  // Korrektur: Regie ins Regiefeld
  await text.fill(original)
  await text.blur()
  const direction = page.getByTestId('script-block').first().getByTestId('block-direction')
  await direction.fill('flüsternd')
  await direction.blur()
  await expect(page.getByTestId('approve-blockers')).toHaveCount(0)
  await expect(page.getByTestId('save-status')).toContainText('Gespeichert')
  await shot(page, '05-skript')

  await page.getByTestId('approve-script').click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Skript freigeben' }).click()
  await expect(page.getByText(/ist freigegeben/)).toBeVisible()
  await page.getByTestId('to-production').click()
  await expect(page).toHaveURL(/\/schritt\/produktion$/)
})

test('Schritt 7: Probesynthese, Vorschau, Produktion, Export und Satzkorrektur', async () => {
  await api.idle(projectId)
  const plan = page.getByTestId('production-plan')
  await plan.getByTestId('run-benchmark').click()
  await expect(plan.getByText('Gemessen auf diesem Server:')).toBeVisible({ timeout: 60_000 })
  await expect(plan.getByTestId('estimate')).toContainText('Rechenzeit ca.')
  await api.idle(projectId)

  // Kurze Vorschau
  const preview = page.getByTestId('preview-section')
  await preview.getByTestId('make-preview').click()
  await expect(preview.getByTestId('play-preview')).toBeVisible({ timeout: 90_000 })
  await preview.getByTestId('play-preview').click()
  await expect(page.getByTestId('player-title')).not.toHaveText('Nichts ausgewählt')
  await api.idle(projectId)

  // Vollständige Produktion
  await page.getByTestId('start-production').click()
  await page.getByTestId('confirm-production').getByRole('button', { name: 'Hörbuch erzeugen' }).click()
  const card = page.getByTestId('production-card').first()
  await expect(card).toHaveAttribute('data-status', 'done', { timeout: 240_000 })
  const rows = card.getByTestId('export-row')
  for (const kind of ['m4b', 'mp3_full', 'wav_master']) {
    await expect(rows.and(page.locator(`[data-kind="${kind}"]`))).toHaveCount(1)
  }
  // Download der M4B mit Kapitelmarken und Kennzeichnung (Range-fähig, über die Oberfläche)
  const m4b = rows.and(page.locator('[data-kind="m4b"]'))
  await expect(m4b).toContainText('Kapitelmarken')
  const href = await m4b.getByRole('link', { name: 'Herunterladen' }).getAttribute('href')
  expect(href).toBeTruthy()
  const res = await page.request.get(href!, { headers: { Range: 'bytes=0-15' } })
  expect(res.status()).toBe(206)
  await shot(page, '06-produktion')

  // Satzprüfung: einen Satz neu vertonen, Variante bleibt erhalten, Korrekturen übernehmen
  await card.getByTestId('toggle-qc').click()
  const chapter = card.getByTestId('production-chapter').first()
  await chapter.getByRole('button', { expanded: false }).click()
  const onlyWarn = chapter.getByLabel('Nur auffällige Sätze zeigen')
  if (await onlyWarn.isChecked()) await onlyWarn.uncheck()
  const sentence = chapter.getByTestId('sentence-row').first()
  await sentence.getByTestId('rerender-sentence').click()
  await expect(sentence.getByLabel('Variante wählen')).toBeVisible({ timeout: 60_000 })
  await api.idle(projectId)
  await card.getByTestId('update-production').click()
  await expect(card).toHaveAttribute('data-status', 'done', { timeout: 120_000 })
  await api.idle(projectId)
})
