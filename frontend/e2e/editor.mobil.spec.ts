import { expect, test } from '@playwright/test'
import { Api, audio, expectNoHorizontalOverflow, login, projectIdFrom, shot } from './helpers'

/** Manueller Editor auf dem Telefon: tippen statt ziehen, Mehrfachauswahl und Teilen ohne Maus. */
test('Editor mobil: antippen, mehrere markieren, teilen, zuordnen', async ({ page }) => {
  const api = new Api(page)
  await login(page)
  const p = await api.post<{ id: string }>('/api/projects', { title: 'Sandvik – Editor mobil' })
  /** Auch innere Bereiche dürfen nicht abgeschnitten sein (der Seitenrahmen verdeckt Überlauf sonst). */
  const fits = async () => {
    await expectNoHorizontalOverflow(page)
    const width = page.viewportSize()!.width
    for (const id of ['editor-inspector', 'segment-list', 'editor-tracks']) {
      const box = (await page.getByTestId(id).boundingBox())!
      expect(box.x, id).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width, id).toBeLessThanOrEqual(width)
    }
  }
  try {
    await page.goto(`/projekte/${p.id}/schritt/quellen`)
    expect(projectIdFrom(page)).toBe(p.id)
    await page.getByTestId('file-input').setInputFiles(audio('buch-a-leuchtturm.m4b'))
    await expect(page.getByTestId('source-card')).toHaveCount(1, { timeout: 60_000 })
    await api.idle(p.id)
    await page.getByTestId(/^rights-/).first().click()
    await expect(page.getByTestId(/^rights-/).first()).toHaveAttribute('data-state', 'checked')
    await page.getByRole('button', { name: 'Transkription starten' }).click()
    await expect(page).toHaveURL(/\/schritt\/transkript$/)
    await api.idle(p.id)

    await page.goto(`/projekte/${p.id}/schritt/sprecher`)
    await expectNoHorizontalOverflow(page)
    await page.getByTestId('start-manual').click()
    // 1:1 ist gewählt: ein Name genügt
    await page.getByTestId('mode-one_to_one').click()
    await expect(page.getByTestId('mode-select')).toHaveValue('one_to_one')
    const blocks = page.getByTestId('timeline-segment')
    await blocks.first().tap()
    await expect(page.getByTestId('selection-summary')).toContainText('1 Abschnitt')
    await page.getByTestId('pick-speaker').selectOption('new')
    await page.getByTestId('new-speaker-name').fill('Erzähler')
    await page.getByTestId('assign').click()
    await expect(page.locator('[data-testid="assignment-both"]').first()).toHaveAttribute('data-state', 'manual')
    await fits()
    await shot(page, 'mobil-editor-1')

    // Mehrere markieren über die Liste
    const list = page.getByTestId('segment-list')
    await list.getByRole('checkbox').nth(2).tap()
    await list.getByRole('checkbox').nth(3).tap()
    await expect(page.getByTestId('timeline-selection')).toContainText('markiert')
    await page.getByTestId('quick-assign').getByRole('button').first().tap()
    await expect(page.locator('[data-testid="assignment-both"][data-state="manual"]')).not.toHaveCount(1)

    // Teilen ohne Ziehen: Textstelle markieren
    await list.getByRole('button').first().tap()
    await page.getByRole('button', { name: /Nur einen Teil/ }).tap()
    await page.getByTestId('part-text').evaluate((el: HTMLTextAreaElement) => {
      el.focus()
      el.setSelectionRange(0, 8)
    })
    await page.getByRole('button', { name: 'Teil auswählen' }).tap()
    await expect(page.getByTestId('cut-notice')).toBeVisible()
    // Mit Wortzeiten umfasst der Hörbereich genau die markierten Wörter
    await expect(page.getByTestId('editor-inspector').getByLabel('bis')).not.toHaveValue(/^00:00:05/)
    await fits()
    await shot(page, 'mobil-editor-2-teilen')
  } finally {
    await api.del(`/api/projects/${p.id}`)
  }
})
