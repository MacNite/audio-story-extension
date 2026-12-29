import { useState } from 'react'
import type { DiarizeOptions, DiarizePreset, SpeakerOverview } from '../../../api/types'
import { defaultPreset, parseExpected } from './speakerLogic'

/** Eingaben der Analyse; `options` ist null, solange etwas ungültig ist. */
export function useAnalysisForm(analysis: SpeakerOverview['analysis'] | undefined) {
  const [raw, setRaw] = useState<string | null>(null)
  const [picked, setPicked] = useState<DiarizePreset | null>(null)
  const [isolated, setIsolated] = useState(false)
  const text = raw ?? (analysis?.expected_speakers ? String(analysis.expected_speakers) : '')
  const expected = parseExpected(text)
  const preset = picked ?? defaultPreset(analysis?.preset ?? null, analysis?.default ?? null, analysis?.presets ?? [])
  const options: DiarizeOptions | null =
    expected === null ? null : { expected_speakers: expected, isolated, ...(preset ? { preset } : {}) }
  return { text, setRaw, expected, preset, setPicked, isolated, setIsolated, options }
}
