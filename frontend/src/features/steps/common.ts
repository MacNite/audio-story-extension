import { media } from '../../api/endpoints'
import type { Clip, Segment, Source, Speaker } from '../../api/types'
import { formatPrecise } from '../../lib/format'
import type { Track } from '../../components/player/PlayerContext'

export function sourceTrack(s: Source): Track {
  return {
    id: `source:${s.id}`,
    url: media.sourceOriginal(s.id),
    title: s.display_name,
    subtitle: s.original_filename,
    chapters: s.chapters.length > 1 ? s.chapters.map((c) => ({ title: c.title, start: c.start })) : undefined,
    peaksSourceId: s.has_peaks ? s.id : undefined,
    duration: s.duration_s ?? undefined,
  }
}

/** Quelle (Originalton) oder ihre experimentelle Dialogspur – gleiche Zeitachse. */
export function voiceTrack(s: Source, dialogue: boolean): Track {
  if (!dialogue) return sourceTrack(s)
  return { ...sourceTrack(s), id: `dialogue:${s.id}`, url: media.sourceDialogue(s.id), subtitle: 'Dialogspur (experimentell)' }
}

export function usageOf(s: Pick<Source, 'use_text' | 'use_voice'>): 'text' | 'voice' | 'both' {
  if (s.use_text && s.use_voice) return 'both'
  return s.use_text ? 'text' : 'voice'
}

export function usageToFlags(v: 'text' | 'voice' | 'both'): { use_text: boolean; use_voice: boolean } {
  return { use_text: v !== 'voice', use_voice: v !== 'text' }
}

export function clipTrack(clip: Clip, speaker: Pick<Speaker, 'name'>): Track {
  return {
    id: `clip:${clip.id}:${clip.start}:${clip.end}`,
    url: `${media.clip(clip.id)}?v=${clip.start.toFixed(2)}-${clip.end.toFixed(2)}`,
    title: `Hörprobe ${speaker.name}`,
    subtitle: `${formatPrecise(clip.start)} – ${formatPrecise(clip.end)}`,
  }
}

/** Index des Abschnitts zur Zeit t (Segmente sind nach Start sortiert). */
export function findSegmentAt(segments: Pick<Segment, 'start' | 'end'>[], t: number): number {
  let lo = 0
  let hi = segments.length - 1
  let best = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (segments[mid].start <= t + 0.01) {
      best = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  if (best < 0) return -1
  return t <= segments[best].end + 0.35 ? best : -1
}
