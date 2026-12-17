import { describe, expect, it } from 'vitest'
import { describeDeletion } from './voiceLogic'

describe('Löschumfang von Stimmen', () => {
  it('nennt entfernte Dateien und Synthesen', () => {
    expect(describeDeletion({ files_deleted: 1, renders_deleted: 0 })).toBe('1 Datei, 0 Synthesen entfernt.')
  })

  it('weist auf betroffene Exporte und Sicherungen hin', () => {
    const text = describeDeletion({
      files_deleted: 5,
      renders_deleted: 3,
      productions_affected: [
        { production_id: 'p1', kind: 'production', exports: 3 },
        { production_id: 'p2', kind: 'preview', exports: 0 },
      ],
      backup_note: 'Bereits erstellte Sicherungen enthalten die Daten weiterhin.',
    })
    expect(text).toContain('5 Dateien, 3 Synthesen entfernt.')
    expect(text).toContain('3 fertige Exporte enthalten diese Stimme noch')
    expect(text).toContain('Sicherungen')
  })
})
