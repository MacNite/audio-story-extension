import { describe, expect, it } from 'vitest'
import { limitSummary, parseSpeakerLimit } from './speakerLimit'

describe('parseSpeakerLimit', () => {
  it('akzeptiert ganze Zahlen im erlaubten Bereich', () => {
    expect(parseSpeakerLimit('10', 50)).toBe(10)
    expect(parseSpeakerLimit(' 1 ', 50)).toBe(1)
    expect(parseSpeakerLimit('50', 50)).toBe(50)
  })
  it('lehnt leere, negative, zu große und gebrochene Werte ab', () => {
    for (const raw of ['', '0', '-3', '51', '2.5', 'zehn']) expect(parseSpeakerLimit(raw, 50)).toBeNull()
  })
})

describe('limitSummary', () => {
  it('meldet nur tatsächlich zugeordnete Gruppen', () => {
    expect(limitSummary({ max_speakers: 10, merged_by_limit: 240 })).toEqual({ limit: 10, merged: 240 })
    expect(limitSummary({ max_speakers: 10, merged_by_limit: 0 })).toBeNull()
    expect(limitSummary(null)).toBeNull()
  })
})
