import { expect, test, type Browser, type Page } from '@playwright/test'
import { Api, login, shot } from './helpers'

/**
 * Benutzerverwaltung über die Oberfläche (Desktop): Administration legt ein Konto an, das Konto legt beim
 * ersten Anmelden ein eigenes Passwort fest und erstellt ein privates Projekt, das die Administration
 * nicht sieht. Nach dem Freigeben sehen es alle; verwalten darf es weiterhin nur das eigene Konto.
 */
test.describe.configure({ mode: 'serial' })

const NAME = `e2e-${Date.now().toString(36)}`
const NEW_PASSWORD = 'mein-eigenes-passwort-42'
const PROJECT = `Privates Hörspiel ${NAME}`

let admin: Page
let startPassword = ''

async function userPage(browser: Browser, password: string): Promise<Page> {
  const ctx = await browser.newContext({ locale: 'de-DE' })
  const page = await ctx.newPage()
  await page.goto('/anmelden')
  await page.getByLabel('Benutzername').fill(NAME)
  await page.getByLabel('Passwort').fill(password)
  await page.getByRole('button', { name: 'Anmelden' }).click()
  return page
}

test.beforeAll(async ({ browser }) => {
  admin = await browser.newPage()
  await login(admin)
})

test.afterAll(async () => {
  // Aufräumen: Testkonto samt Projekt entfernen (Projekt geht an die Administration und wird gelöscht)
  const api = new Api(admin)
  const users = await api.get<{ id: string; username: string }[]>('/api/users')
  const me = await api.get<{ id: string }>('/api/auth/me')
  const u = users.find((x) => x.username === NAME)
  if (u) {
    await admin.request.delete(`/api/users/${u.id}?transfer_to=${me.id}`, {
      headers: { 'X-CSRF-Token': (await admin.context().cookies()).find((c) => c.name === 'hoerwerk_csrf')?.value ?? '' },
    })
  }
  const projects = await api.get<{ id: string; title: string }[]>('/api/projects')
  for (const p of projects.filter((x) => x.title === PROJECT)) await api.del(`/api/projects/${p.id}`)
})

test('Administration legt ein Konto an', async () => {
  await admin.getByRole('link', { name: 'Benutzer' }).click()
  await expect(admin.getByRole('heading', { name: 'Benutzer', level: 1 })).toBeVisible()
  await admin.getByRole('button', { name: 'Benutzer anlegen' }).first().click()
  const dialog = admin.getByRole('dialog', { name: 'Benutzer anlegen' })
  await dialog.getByLabel('Benutzername').fill(NAME)
  startPassword = await dialog.getByLabel('Startpasswort').inputValue()
  expect(startPassword.length).toBeGreaterThanOrEqual(10)
  await expect(dialog.getByRole('radio', { name: 'Bearbeitung' })).toHaveAttribute('aria-checked', 'true')
  await dialog.getByRole('button', { name: 'Anlegen' }).click()
  const row = admin.getByRole('listitem', { name: `Benutzer ${NAME}` })
  await expect(row).toBeVisible()
  await expect(row.getByText('Passwortwechsel offen')).toBeVisible()
  await shot(admin, 'benutzer-liste')
})

test('Neues Konto: eigenes Passwort, privates Projekt, keine Einrichtung', async ({ browser }) => {
  const page = await userPage(browser, startPassword)
  await expect(page.getByRole('heading', { name: 'Eigenes Passwort festlegen' })).toBeVisible()
  await page.getByLabel('Bisheriges Passwort').fill(startPassword)
  await page.getByLabel('Neues Passwort', { exact: true }).fill(NEW_PASSWORD)
  await page.getByLabel('Neues Passwort wiederholen').fill(NEW_PASSWORD)
  await page.getByRole('button', { name: 'Passwort speichern' }).click()
  await expect(page.getByRole('heading', { name: 'Projekte', level: 1 })).toBeVisible()
  // Keine Verwaltung für Bearbeitungskonten
  const nav = page.getByRole('navigation', { name: 'Hauptnavigation' })
  await expect(nav.getByRole('link', { name: 'Einrichtung' })).toHaveCount(0)
  await expect(nav.getByRole('link', { name: 'Benutzer' })).toHaveCount(0)
  await page.goto('/einrichtung')
  await expect(page.getByRole('heading', { name: 'Nur für die Administration' })).toBeVisible()
  // Privates Projekt anlegen
  await page.goto('/projekte')
  await page.getByRole('button', { name: 'Neues Projekt' }).click()
  const dialog = page.getByRole('dialog', { name: 'Neues Projekt' })
  await dialog.getByLabel('Titel').fill(PROJECT)
  await expect(dialog.getByRole('radio', { name: 'Nur für mich' })).toHaveAttribute('aria-checked', 'true')
  await dialog.getByRole('button', { name: 'Projekt anlegen' }).click()
  await expect(page).toHaveURL(/\/schritt\/quellen$/)
  await page.context().close()
})

test('Privates Projekt ist für die Administration unsichtbar, geteiltes sichtbar', async ({ browser }) => {
  await admin.goto('/projekte')
  await expect(admin.getByRole('heading', { name: 'Projekte', level: 1 })).toBeVisible()
  await expect(admin.getByRole('article', { name: `Projekt ${PROJECT}` })).toHaveCount(0)

  const page = await userPage(browser, NEW_PASSWORD)
  const card = page.getByRole('article', { name: `Projekt ${PROJECT}` })
  await expect(card.getByText('Privat', { exact: true })).toBeVisible()
  await card.getByRole('button', { name: `Aktionen für ${PROJECT}` }).click()
  await page.getByRole('menuitem', { name: 'Für alle Benutzer freigeben' }).click()
  await expect(card.getByText('Geteilt', { exact: true })).toBeVisible()
  await page.context().close()

  await admin.reload()
  const shared = admin.getByRole('article', { name: `Projekt ${PROJECT}` })
  await expect(shared.getByText(`Geteilt · von ${NAME}`)).toBeVisible()
  // Administration darf geteilte Projekte verwalten, aber nicht fremd-privat stellen
  await shared.getByRole('button', { name: `Aktionen für ${PROJECT}` }).click()
  await expect(admin.getByRole('menuitem', { name: 'Projekt löschen …' })).toBeVisible()
  await expect(admin.getByRole('menuitem', { name: 'Nur für mich sichtbar machen' })).toHaveCount(0)
  await admin.keyboard.press('Escape')
  await shot(admin, 'projekte-geteilt')
})

test('Gesperrtes Konto kann sich nicht mehr anmelden', async ({ browser }) => {
  await admin.goto('/benutzer')
  const row = admin.getByRole('listitem', { name: `Benutzer ${NAME}` })
  await row.getByRole('button', { name: `Aktionen für ${NAME}` }).click()
  await admin.getByRole('menuitem', { name: 'Sperren (sofort abmelden)' }).click()
  await expect(row.getByText('Gesperrt')).toBeVisible()
  const page = await userPage(browser, NEW_PASSWORD)
  await expect(page.getByText('Dieses Konto ist gesperrt.')).toBeVisible()
  await page.context().close()
})
