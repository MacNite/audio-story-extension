import { media } from '../../../api/endpoints'
import type { BasisClip, ReferenceDeleteResult, RoleBasis, Voice, VoiceVersion } from '../../../api/types'
import type { Track } from '../../../components/player/PlayerContext'
import { formatNumber, formatPrecise } from '../../../lib/format'

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** Was beim Löschen von Referenzdaten passiert – für Dialog und Ergebnis-Hinweis (Schritt 4). */
export const REFERENCE_DELETE_SCOPE =
  'Gelöscht werden das Referenzaudio aller Versionen dieser Stimme, bei Referenzstimmen auch der Referenztext, alle damit erzeugten Sätze und Testsätze sowie die Vorhörproben des Projekts. Die Originalquellen bleiben erhalten.'

export const DELETE_LIMITS =
  'Fertige Exporte in Schritt 6 werden nicht automatisch gelöscht. Bereits erstellte Sicherungen enthalten die Daten weiterhin.'

/** Zusammenfassung nach dem Löschen: entfernte Dateien, betroffene Exporte, Hinweis auf Sicherungen. */
export function describeDeletion(r: ReferenceDeleteResult): string {
  const parts = [`${plural(r.files_deleted, 'Datei', 'Dateien')}, ${plural(r.renders_deleted, 'Synthese', 'Synthesen')} entfernt.`]
  const affected = (r.productions_affected ?? []).filter((p) => p.exports > 0)
  if (affected.length) {
    const exports = affected.reduce((n, p) => n + p.exports, 0)
    parts.push(
      `${plural(exports, 'fertiger Export enthält', 'fertige Exporte enthalten')} diese Stimme noch – bei Bedarf in Schritt 6 löschen.`,
    )
  }
  if (r.backup_note) parts.push(r.backup_note)
  return parts.join(' ')
}

const isReference = (v: Pick<VoiceVersion, 'origin'>) => (v.origin as Record<string, unknown>).type === 'reference'
export const clipIdOf = (v: Pick<VoiceVersion, 'origin'>) => String((v.origin as Record<string, unknown>).clip_id ?? '')

export interface BasisView {
  /** Bestätigte, aktuell verwendete Referenzversion */
  active: VoiceVersion | null
  /** Gewählte Referenz, die noch bestätigt werden muss (neuer als die aktive) */
  pending: VoiceVersion | null
  /** Empfehlung – nur solange noch nichts gewählt ist */
  suggested: BasisClip | null
  /** Stimme ohne Hörprobe als Grundlage, obwohl die Rolle Hörproben hat (Altbestand) */
  legacy: boolean
}

/** Worauf beruht die Stimme einer Rolle gerade? Empfehlung, Auswahl und Bestätigung bleiben getrennt. */
export function basisView(voice: Voice | undefined, basis: RoleBasis | undefined): BasisView {
  const active = voice?.versions.find((v) => v.id === voice.current_version_id && isReference(v)) ?? null
  const newest = [...(voice?.versions ?? [])].sort((a, b) => b.version - a.version)[0]
  const pending = newest && !newest.confirmed_at && isReference(newest) && newest.version > (active?.version ?? 0) ? newest : null
  const legacy = !!voice && voice.kind !== 'reference' && !!basis?.required
  const suggested = active || pending ? null : (basis?.clips.find((c) => c.id === basis.suggested_clip_id) ?? null)
  return { active, pending, suggested, legacy }
}

/** Wofür wurde eine Hörprobe in dieser Stimme verwendet? Früher verwendet heißt nicht aktiv. */
export function clipUse(voice: Voice, clipId: string): { state: 'active' | 'pending' | 'earlier'; version: number } | null {
  const view = basisView(voice, undefined)
  if (view.active && clipIdOf(view.active) === clipId) return { state: 'active', version: view.active.version }
  if (view.pending && clipIdOf(view.pending) === clipId) return { state: 'pending', version: view.pending.version }
  const old = voice.versions.filter((v) => isReference(v) && clipIdOf(v) === clipId).sort((a, b) => b.version - a.version)[0]
  return old ? { state: 'earlier', version: old.version } : null
}

/** Herkunft einer Version in Worten – immer aus ihrer eigenen, gespeicherten Herkunft. */
export function originText(v: VoiceVersion): string {
  const o = v.origin as Record<string, unknown>
  if (o.type === 'design') return `Stimmdesign: „${String(o.instruct ?? '')}“ (nicht aus einer Hörprobe)`
  if (o.type === 'standard') return `Standardstimme ${String(o.voice ?? v.standard_voice ?? '')} (nicht aus einer Hörprobe)`
  if (o.type === 'reference') {
    const who = [v.basis?.speaker_name || String(o.speaker_name ?? ''), v.basis?.source_name || String(o.source_name ?? '')].filter(Boolean)
    return `Hörprobe ${[...who, clipRange(Number(o.start ?? 0), Number(o.end ?? 0))].join(' · ')}`
  }
  return o.derived_from ? `Abgeleitet von früherer Version${o.reason ? ` (${String(o.reason)})` : ''}` : ''
}

export function clipRange(start: number, end: number): string {
  return `${formatPrecise(start)} – ${formatPrecise(end)} (${formatNumber(end - start, 1)} s)`
}

export function basisClipTrack(c: BasisClip): Track {
  return {
    id: `clip:${c.id}:${c.start}:${c.end}`,
    url: `${media.clip(c.id)}?v=${c.start.toFixed(2)}-${c.end.toFixed(2)}`,
    title: `Hörprobe ${c.speaker_name}`,
    subtitle: clipRange(c.start, c.end),
  }
}
