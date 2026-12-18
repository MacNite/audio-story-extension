import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'

export const USER = process.env.E2E_USER ?? 'admin'
export const PASSWORD = process.env.E2E_PASSWORD ?? ''
export const AUDIO_DIR = resolve(process.env.E2E_AUDIO_DIR ?? '../testdata/generated')
export const PROJECT_TITLE = 'Sandvik – UI-Test'

export function audio(name: string): string {
  const p = resolve(AUDIO_DIR, name)
  if (!existsSync(p)) throw new Error(`Testaudio fehlt: ${p} (scripts/make_test_audio.py ausführen)`)
  return p
}

/** Bildschirmfoto für die CI-Artefakte (nur synthetische Testdaten). */
export async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: `test-results/screens/${name}.png`, fullPage: false })
}

export async function login(page: Page): Promise<void> {
  if (!PASSWORD) throw new Error('E2E_PASSWORD setzen')
  await page.goto('/anmelden')
  await page.getByLabel('Benutzername').fill(USER)
  await page.getByLabel('Passwort').fill(PASSWORD)
  await page.getByRole('button', { name: 'Anmelden' }).click()
  await expect(page).toHaveURL(/\/projekte$/)
}

/** API-Zugriff mit derselben Sitzung wie die Seite (Cookies + CSRF-Token). */
export class Api {
  constructor(
    private readonly page: Page,
    private readonly request: APIRequestContext = page.request,
  ) {}

  private async csrf(): Promise<string> {
    const cookies = await this.page.context().cookies()
    return cookies.find((c) => c.name === 'hoerwerk_csrf')?.value ?? ''
  }

  async get<T = unknown>(url: string): Promise<T> {
    const r = await this.request.get(url)
    expect(r.status(), `GET ${url}: ${await r.text()}`).toBe(200)
    return (await r.json()) as T
  }

  async post<T = unknown>(url: string, data?: unknown): Promise<T> {
    const r = await this.request.post(url, { data: data ?? {}, headers: { 'X-CSRF-Token': await this.csrf() } })
    expect(r.ok(), `POST ${url}: ${r.status()} ${await r.text()}`).toBeTruthy()
    return (await r.json()) as T
  }

  async put<T = unknown>(url: string, data?: unknown): Promise<T> {
    const r = await this.request.put(url, { data: data ?? {}, headers: { 'X-CSRF-Token': await this.csrf() } })
    expect(r.ok(), `PUT ${url}: ${r.status()} ${await r.text()}`).toBeTruthy()
    return (await r.json()) as T
  }

  async del(url: string): Promise<void> {
    const r = await this.request.delete(url, { headers: { 'X-CSRF-Token': await this.csrf() } })
    expect(r.ok(), `DELETE ${url}: ${r.status()} ${await r.text()}`).toBeTruthy()
  }

  /** Wartet, bis im Projekt keine Aufträge (optional bestimmter Arten) mehr offen sind. */
  async idle(projectId: string, timeoutMs = 180_000): Promise<void> {
    await expect
      .poll(
        async () => {
          const jobs = await this.get<Array<{ status: string }>>(`/api/jobs?project_id=${projectId}&active=true`)
          return jobs.filter((j) => ['queued', 'waiting', 'running'].includes(j.status)).length
        },
        { timeout: timeoutMs, intervals: [500, 1000, 2000] },
      )
      .toBe(0)
  }
}

/** Projekt-ID aus der aktuellen URL. */
export function projectIdFrom(page: Page): string {
  const m = /\/projekte\/([^/]+)/.exec(page.url())
  if (!m) throw new Error(`Keine Projekt-URL: ${page.url()}`)
  return m[1]
}

/** Prüft, dass die Seite nicht waagerecht über den Bildschirm hinausragt. */
export async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow, 'Seite ragt waagerecht über den Bildschirm hinaus').toBeLessThanOrEqual(1)
}
