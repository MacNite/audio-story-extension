import type { ExternalImportResult, ExternalTask, ScriptVersionDetail } from '../../../api/types'

export const EXTERNAL_TASK_LABEL: Record<ExternalTask, string> = {
  outline: 'Handlungsplan',
  chapter: 'Szenen eines Kapitels',
  scene: 'Szene neu schreiben',
  bible: 'Serienbibel überarbeiten',
}

/** Kurzfassung nach erfolgreicher Übernahme (für die Bestätigung). */
export function importSummary(res: Extract<ExternalImportResult, { ok: true }>): string {
  switch (res.task) {
    case 'outline':
      return `Handlungsplan mit ${res.chapters ?? 0} ${res.chapters === 1 ? 'Kapitel' : 'Kapiteln'} übernommen.`
    case 'bible':
      return `Serienbibel übernommen (Version ${res.bible_version ?? '–'}).`
    default: {
      const parts = [`${res.written?.length ?? 0} ${res.written?.length === 1 ? 'Szene' : 'Szenen'} übernommen`]
      if (res.skipped?.length) parts.push(`${res.skipped.length} schon vorhanden und übersprungen (${res.skipped.join(', ')})`)
      if (res.missing?.length) parts.push(`noch offen: ${res.missing.join(', ')}`)
      return `${parts.join(' · ')}.`
    }
  }
}

/** Szenen des Plans, die noch keinen Text haben. */
export function missingScenes(version: ScriptVersionDetail, chapterIndex: number): string[] {
  const ch = version.outline.chapters?.[chapterIndex]
  if (!ch) return []
  const written = new Set(version.blocks.map((b) => b.scene_id).filter(Boolean))
  return ch.scenes.map((s) => s.id).filter((id) => !written.has(id))
}

/** Datei im Browser speichern (Inhalt kommt aus der API-Antwort, nie aus einer URL). */
export function downloadText(filename: string, text: string): void {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
