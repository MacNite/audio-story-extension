import { readCookie } from '../lib/cookies'

export const CSRF_COOKIE = 'hoerwerk_csrf'
export const CSRF_HEADER = 'X-CSRF-Token'
export const CLIENT_HEADER = 'X-Client-Id'
const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

/** Fehler der API mit verständlicher Meldung und Abhilfe (Backend liefert `{message, hint}`). */
export class ApiError extends Error {
  readonly status: number
  readonly hint: string | null
  readonly body: unknown

  constructor(status: number, message: string, hint: string | null = null, body: unknown = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.hint = hint
    this.body = body
  }

  get isNetwork(): boolean {
    return this.status === 0
  }
}

/** Zufällige Kennung dieses Tabs: Live-Ereignisse zu eigenen Änderungen lösen hier kein Neuladen aus. */
export const CLIENT_ID = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join('')

let csrfFallback: string | null = null
let unauthorizedHandler: (() => void) | null = null

/** Token aus Login-/Me-Antwort merken (falls das Cookie nicht lesbar ist). */
export function rememberCsrf(token: string | null): void {
  csrfFallback = token
}

export function csrfToken(): string | null {
  return readCookie(CSRF_COOKIE) ?? csrfFallback
}

/** Wird bei 401 aufgerufen (Weiterleitung zur Anmeldung mit Rücksprungadresse). */
export function setUnauthorizedHandler(fn: (() => void) | null): void {
  unauthorizedHandler = fn
}

export interface RequestOptions {
  method?: string
  body?: unknown
  /** Roh-Body (z. B. Blob für Uploads); dann wird nicht als JSON serialisiert. */
  rawBody?: BodyInit
  headers?: Record<string, string>
  signal?: AbortSignal
  /** Bei 401 nicht zur Anmeldung umleiten (z. B. Login selbst). */
  skipAuthRedirect?: boolean
  /** Antwort als Text statt JSON lesen. */
  asText?: boolean
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

let fetchImpl: FetchLike = (input, init) => fetch(input, init)

/** Für Tests: fetch ersetzen. */
export function setFetch(fn: FetchLike): void {
  fetchImpl = fn
}

export function buildHeaders(method: string, opts: RequestOptions): Record<string, string> {
  const headers: Record<string, string> = { Accept: 'application/json', ...(opts.headers ?? {}) }
  if (opts.body !== undefined && opts.rawBody === undefined) headers['Content-Type'] = 'application/json'
  if (UNSAFE.has(method)) {
    const token = csrfToken()
    if (token) headers[CSRF_HEADER] = token
    headers[CLIENT_HEADER] = CLIENT_ID
  }
  return headers
}

async function parseError(res: Response): Promise<ApiError> {
  let body: unknown = null
  let message = `Anfrage fehlgeschlagen (HTTP ${res.status}).`
  let hint: string | null = null
  try {
    const text = await res.text()
    if (text) {
      try {
        body = JSON.parse(text)
      } catch {
        body = text
      }
    }
  } catch {
    // ignorieren – Standardmeldung bleibt
  }
  if (body && typeof body === 'object') {
    const b = body as { message?: unknown; hint?: unknown; detail?: unknown }
    if (typeof b.message === 'string' && b.message) message = b.message
    else if (typeof b.detail === 'string' && b.detail) message = b.detail
    if (typeof b.hint === 'string' && b.hint) hint = b.hint
  } else if (res.status === 502 || res.status === 503 || res.status === 504) {
    message = 'Der Server ist gerade nicht erreichbar.'
    hint = 'Bitte prüfe, ob Hörwerk läuft, und versuche es erneut.'
  } else if (res.status === 413) {
    message = 'Die Anfrage ist zu groß.'
  }
  return new ApiError(res.status, message, hint, body)
}

/** Zentrale Anfrage: Same-Origin, Cookies, CSRF-Header, einheitliche Fehler. */
export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = (opts.method ?? (opts.body !== undefined || opts.rawBody !== undefined ? 'POST' : 'GET')).toUpperCase()
  const init: RequestInit = {
    method,
    headers: buildHeaders(method, opts),
    credentials: 'same-origin',
    signal: opts.signal,
  }
  if (opts.rawBody !== undefined) init.body = opts.rawBody
  else if (opts.body !== undefined) init.body = JSON.stringify(opts.body)
  let res: Response
  try {
    res = await fetchImpl(path, init)
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(
      0,
      'Keine Verbindung zum Server.',
      'Netzwerk prüfen – die Aktion kann danach erneut versucht werden.',
    )
  }
  if (res.status === 401) {
    const err = await parseError(res)
    if (!opts.skipAuthRedirect && unauthorizedHandler) unauthorizedHandler()
    throw err
  }
  if (!res.ok) throw await parseError(res)
  if (res.status === 204) return undefined as T
  if (opts.asText) return (await res.text()) as T
  const text = await res.text()
  if (!text) return undefined as T
  try {
    return JSON.parse(text) as T
  } catch {
    return text as T
  }
}

export const api = {
  get: <T>(path: string, opts?: RequestOptions) => request<T>(path, { ...opts, method: 'GET' }),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>(path, { ...opts, method: 'POST', body: body ?? {} }),
  put: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>(path, { ...opts, method: 'PUT', body: body ?? {} }),
  patch: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>(path, { ...opts, method: 'PATCH', body: body ?? {} }),
  delete: <T>(path: string, opts?: RequestOptions) => request<T>(path, { ...opts, method: 'DELETE' }),
}

/** Multipart-Upload (Cover, Musik/Geräusche) mit CSRF-Header. */
export function postForm<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', rawBody: form })
}

/** Verständliche Meldung für beliebige Fehler. */
export function errorMessage(err: unknown): { message: string; hint: string | null } {
  if (err instanceof ApiError) return { message: err.message, hint: err.hint }
  if (err instanceof Error) return { message: err.message || 'Unbekannter Fehler.', hint: null }
  return { message: 'Unbekannter Fehler.', hint: null }
}

/** Maschinenlesbare Fehlerart des Servers, z. B. „stale_revision“. */
export function errorCode(err: unknown): string | null {
  const code = err instanceof ApiError && err.body && typeof err.body === 'object' ? (err.body as { code?: unknown }).code : null
  return typeof code === 'string' ? code : null
}

export function isApiError(err: unknown, status?: number): err is ApiError {
  return err instanceof ApiError && (status === undefined || err.status === status)
}
