import type {
  AudioResource,
  Cue,
  CueLayer,
  CueOrigin,
  CueOverview,
  CueRule,
  CueScope,
  InsertEntry,
  LayerState,
  Placement,
  SequenceChapter,
} from '../../../api/resources'
import type { Track } from '../../../components/player/PlayerContext'

export const SCOPE_LABEL: Record<CueScope, string> = {
  book_start: 'Buchanfang',
  book_end: 'Buchende',
  chapter_start: 'Kapitelanfang',
  chapter_end: 'Kapitelende',
  between: 'Zwischen den Kapiteln',
  scene_start: 'Szenenanfang',
  scene_end: 'Szenenende',
  block_before: 'Vor Textabschnitt',
  block_after: 'Nach Textabschnitt',
}

export const PLACEMENT_LABEL: Record<Placement, string> = {
  book_start: 'Einmal am Buchanfang',
  book_end: 'Einmal am Buchende',
  chapter_start: 'Vor jedem Kapitel',
  chapter_end: 'Nach jedem Kapitel',
  between: 'Zwischen den Kapiteln',
  manual: 'Nur manuell',
}

export const ORIGIN_LABEL: Record<CueOrigin, string> = {
  default: 'Projektvorgabe',
  script: 'Skript (Schritt 5)',
  production: 'Produktion (Schritt 7)',
}

export type TargetKind = 'none' | 'chapter' | 'scene' | 'block'

export function targetKind(scope: CueScope): TargetKind {
  if (scope === 'book_start' || scope === 'book_end') return 'none'
  if (scope.startsWith('scene')) return 'scene'
  if (scope.startsWith('block')) return 'block'
  return 'chapter'
}

export function resourceTrack(r: Pick<AudioResource, 'id' | 'url' | 'title' | 'duration_s' | 'download'>): Track {
  return { id: `resource:${r.id}`, url: r.url, title: r.title, subtitle: 'Audioressource', duration: r.duration_s || undefined, download: r.download }
}

/** Kennung einer neuen Platzierung. `randomUUID` gibt es nur über HTTPS – Hörwerk läuft oft per HTTP im Heimnetz. */
export function newCueId(): string {
  return [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join('')
}

/** Regel einer Ressource in einer Ebene ändern; leere Angaben erben wieder. */
export function withRule(layer: LayerState, resourceId: string, patch: CueRule): LayerState {
  const next: CueRule = { ...layer.rules[resourceId], ...patch }
  const rules = { ...layer.rules }
  if (next.placement == null && next.skip == null && next.excluded == null) delete rules[resourceId]
  else rules[resourceId] = next
  return { ...layer, rules }
}

export interface EffectiveRule {
  placement: Placement
  placementOrigin: CueOrigin
  skip: string[]
  excluded: boolean
}

/** Wirksame Regel aus Sicht einer Ebene (Projektvorgabe → Skript → Produktion). */
export function effectiveRule(data: CueOverview, layer: CueLayer, r: Pick<AudioResource, 'id' | 'default_placement'>): EffectiveRule {
  const chain: CueLayer[] = layer === 'production' ? ['production', 'script'] : ['script']
  const find = <K extends keyof CueRule>(name: K): [CueRule[K], CueOrigin] => {
    for (const l of chain) {
      const v = data.layers[l].rules[r.id]?.[name]
      if (v != null) return [v, l]
    }
    return [undefined, 'default']
  }
  const [placement, placementOrigin] = find('placement')
  return {
    placement: placement ?? r.default_placement,
    placementOrigin,
    skip: find('skip')[0] ?? [],
    excluded: !!find('excluded')[0],
  }
}

export interface EffectiveCue {
  /** Kennung in der Abspielfolge („cue:<id>“); übersteuerte Platzierungen behalten die des Skripts */
  key: string
  cue: Cue
  origin: CueLayer
  /** Zugrunde liegende Platzierung des Skripts (nur Produktion) */
  base: Cue | null
}

/** Einzelplatzierungen aus Sicht einer Ebene, in der Reihenfolge des Servers. */
export function effectiveCues(data: CueOverview, layer: CueLayer): EffectiveCue[] {
  const script = data.layers.script.cues
  if (layer === 'script') return script.map((cue) => ({ key: `cue:${cue.id}`, cue, origin: 'script', base: null }))
  const production = data.layers.production.cues
  const known = new Set(script.map((c) => c.id))
  const out: EffectiveCue[] = script.map((s) => {
    const o = production.find((c) => c.base_cue_id === s.id)
    return { key: `cue:${s.id}`, cue: o ?? s, origin: o ? 'production' : 'script', base: s }
  })
  for (const c of production) {
    if (c.base_cue_id && known.has(c.base_cue_id)) continue
    out.push({ key: `cue:${c.base_cue_id ?? c.id}`, cue: c, origin: 'production', base: null })
  }
  return out
}

/** Platzierung ändern. In der Produktion entsteht für eine Skript-Platzierung eine Übersteuerung. */
export function patchCue(layer: LayerState, name: CueLayer, item: EffectiveCue, patch: Partial<Cue>): LayerState {
  if (item.origin === name) {
    return { ...layer, cues: layer.cues.map((c) => (c.id === item.cue.id ? { ...c, ...patch } : c)) }
  }
  // Schon übersteuert (z. B. schneller Doppelklick)? Dann diese Übersteuerung ändern.
  const existing = layer.cues.find((c) => c.base_cue_id === item.cue.id)
  if (existing) return { ...layer, cues: layer.cues.map((c) => (c === existing ? { ...c, ...patch } : c)) }
  return { ...layer, cues: [...layer.cues, { ...item.cue, id: newCueId(), base_cue_id: item.cue.id, ...patch }] }
}

/** Eigene Platzierung bzw. Übersteuerung dieser Ebene entfernen. */
export function removeCue(layer: LayerState, id: string): LayerState {
  return { ...layer, cues: layer.cues.filter((c) => c.id !== id) }
}

export function addCues(layer: LayerState, resourceId: string, scope: CueScope, targets: (string | null)[]): LayerState {
  const added = targets.map((target_sid): Cue => ({
    id: newCueId(),
    resource_id: resourceId,
    base_cue_id: null,
    scope,
    target_sid,
    enabled: true,
  }))
  return { ...layer, cues: [...layer.cues, ...added] }
}

/** Einfügungen, die am selben Anker eines Kapitels liegen – nur sie lassen sich untereinander ordnen. */
export function anchorKeys(chapter: SequenceChapter, anchor: string): string[] {
  return chapter.entries.filter((e): e is InsertEntry => e.kind === 'insert' && e.anchor === anchor).map((e) => e.key)
}

/**
 * Einfügung an ihrem Anker um einen Platz verschieben. Liegen dort nur Regeln („vor jedem Kapitel“), gilt die
 * neue Reihenfolge für alle Kapitel; sonst nur für diese Stelle.
 */
export function moveAtAnchor(layer: LayerState, scope: CueScope, anchor: string, keys: string[], key: string, dir: -1 | 1): LayerState {
  const from = keys.indexOf(key)
  const to = from + dir
  if (from < 0 || to < 0 || to >= keys.length) return layer
  const next = [...keys]
  ;[next[from], next[to]] = [next[to], next[from]]
  const order = { ...layer.order }
  if (keys.every((k) => k.startsWith('default:'))) {
    for (const a of Object.keys(order)) if (a === scope || a.startsWith(`${scope}:`)) delete order[a]
    order[scope] = next
  } else order[anchor] = next
  return { ...layer, order }
}

/** Hat diese Ebene eigene Angaben (für „Alles zurücksetzen“)? */
export function hasOverrides(layer: LayerState): boolean {
  return layer.cues.length > 0 || Object.keys(layer.rules).length > 0 || Object.keys(layer.order).length > 0
}

export interface ChapterMarkers {
  start: InsertEntry[]
  end: InsertEntry[]
  /** Vor bzw. nach einem Block, je Blockkennung */
  before: Map<string, InsertEntry[]>
  after: Map<string, InsertEntry[]>
}

/** Einfügungen eines Kapitels für den Skripttext aufbereiten: wo stehen die Markierungen zwischen den Blöcken? */
export function chapterMarkers(data: CueOverview, chapterSid: string): ChapterMarkers {
  const out: ChapterMarkers = { start: [], end: [], before: new Map(), after: new Map() }
  const chapter = data.script.sequence.find((c) => c.sid === chapterSid)
  const blocks = data.structure.find((c) => c.sid === chapterSid)?.blocks ?? []
  const push = (map: Map<string, InsertEntry[]>, sid: string | undefined, e: InsertEntry) => {
    if (sid) map.set(sid, [...(map.get(sid) ?? []), e])
  }
  for (const e of chapter?.entries ?? []) {
    if (e.kind !== 'insert') continue
    const target = e.anchor.slice(e.scope.length + 1)
    if (e.scope === 'book_start' || e.scope === 'chapter_start') out.start.push(e)
    else if (e.scope === 'chapter_end' || e.scope === 'between' || e.scope === 'book_end') out.end.push(e)
    else if (e.scope === 'block_before') push(out.before, target, e)
    else if (e.scope === 'block_after') push(out.after, target, e)
    else {
      const scene = blocks.filter((b) => b.scene_id === target)
      if (e.scope === 'scene_start') push(out.before, scene[0]?.sid, e)
      else push(out.after, scene[scene.length - 1]?.sid, e)
    }
  }
  return out
}
