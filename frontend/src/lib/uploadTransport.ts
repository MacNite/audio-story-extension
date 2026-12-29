import { ApiError, CSRF_HEADER, csrfToken } from '../api/client'
import { sourceApi } from '../api/endpoints'
import { resourceApi } from '../api/resources'
import type { UploadInfo } from '../api/types'
import type { UploadTransport } from './upload'

/** Sendet einen Teil per XHR (für Fortschrittsereignisse beim Hochladen). */
export function xhrSendChunk(
  uploadId: string,
  offset: number,
  chunk: Blob,
  onProgress: (loaded: number) => void,
  signal: AbortSignal,
): Promise<UploadInfo> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PATCH', `/api/uploads/${encodeURIComponent(uploadId)}`)
    xhr.withCredentials = true
    xhr.setRequestHeader('Content-Type', 'application/offset+octet-stream')
    xhr.setRequestHeader('Upload-Offset', String(offset))
    xhr.setRequestHeader('Accept', 'application/json')
    const token = csrfToken()
    if (token) xhr.setRequestHeader(CSRF_HEADER, token)
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable || ev.loaded) onProgress(ev.loaded)
    }
    const onAbort = () => xhr.abort()
    signal.addEventListener('abort', onAbort, { once: true })
    xhr.onload = () => {
      signal.removeEventListener('abort', onAbort)
      let body: unknown
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null
      } catch {
        body = xhr.responseText
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as UploadInfo)
        return
      }
      const b = (body && typeof body === 'object' ? body : {}) as { message?: string; hint?: string | null }
      reject(new ApiError(xhr.status, b.message || `Upload-Teil abgelehnt (HTTP ${xhr.status}).`, b.hint ?? null, body))
    }
    xhr.onerror = () => {
      signal.removeEventListener('abort', onAbort)
      reject(new ApiError(0, 'Verbindung beim Hochladen unterbrochen.', 'Der Upload wird automatisch fortgesetzt.'))
    }
    xhr.onabort = () => {
      signal.removeEventListener('abort', onAbort)
      reject(new DOMException('Abgebrochen', 'AbortError'))
    }
    xhr.send(chunk)
  })
}

export const browserUploadTransport: UploadTransport = {
  create: (projectId, filename, size) => sourceApi.createUpload(projectId, filename, size),
  get: (id) => sourceApi.getUpload(id),
  sendChunk: xhrSendChunk,
  complete: (id) => sourceApi.completeUpload(id),
  abort: async (id) => {
    await sourceApi.abortUpload(id)
  },
}

/** Zusätzliche Audioressourcen: gleicher Übertragungsweg, aber nie eine Quelle. */
export const resourceUploadTransport: UploadTransport = {
  ...browserUploadTransport,
  create: (projectId, filename, size, resourceType) => resourceApi.createUpload(projectId, filename, size, resourceType),
  complete: (id) => resourceApi.completeUpload(id),
}
