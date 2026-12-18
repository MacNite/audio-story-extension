import { describe, expect, it } from 'vitest'
import { downloadUrl } from './download'

describe('downloadUrl', () => {
  it('hängt den Download-Schalter an Medien-URLs an', () => {
    expect(downloadUrl('/api/media/candidates/abc')).toBe('/api/media/candidates/abc?download=1')
    expect(downloadUrl('/api/media/clips/x?v=1.00-2.00')).toBe('/api/media/clips/x?v=1.00-2.00&download=1')
  })
  it('bevorzugt einen ausdrücklichen Download-Link und verdoppelt den Schalter nicht', () => {
    expect(downloadUrl('/api/media/exports/e', '/api/media/exports/e?download=1')).toBe('/api/media/exports/e?download=1')
    expect(downloadUrl('/api/media/exports/e?download=1')).toBe('/api/media/exports/e?download=1')
  })
  it('bietet für fremde oder leere Adressen keinen Download an', () => {
    expect(downloadUrl('https://example.org/a.mp3')).toBeNull()
    expect(downloadUrl('blob:abc')).toBeNull()
    expect(downloadUrl(null)).toBeNull()
  })
})
