import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Pause, Play, Scissors, Star, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { isApiError } from '../../../api/client'
import { sourceApi, speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Clip, Source, Speaker } from '../../../api/types'
import { usePlayer, usePlayerTime } from '../../../components/player/PlayerContext'
import { RegionWaveform } from '../../../components/player/Waveform'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Input, Textarea } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { useSave } from '../../../hooks/useSave'
import { cn } from '../../../lib/cn'
import { formatNumber, formatPrecise, parseClock } from '../../../lib/format'
import { clipTrack, sourceTrack } from '../common'

const PAD = 3

/** Hörprobe zuschneiden: Bereich auf der Wellenform ziehen oder Zeiten eingeben. */
function ClipTrimmer({
  projectId,
  clip,
  source,
  color,
  onDone,
}: {
  projectId: string
  clip: Clip
  source: Source | undefined
  color: string
  onDone: () => void
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const t = usePlayerTime()
  const duration = source?.duration_s ?? clip.end + PAD
  const winStart = Math.max(0, clip.start - PAD)
  const winEnd = Math.min(duration, clip.end + PAD)
  const [range, setRange] = useState({ start: clip.start, end: clip.end })
  const [startText, setStartText] = useState(formatPrecise(clip.start))
  const [endText, setEndText] = useState(formatPrecise(clip.end))
  const peaks = useQuery({
    queryKey: qk.regionPeaks(clip.source_id, winStart, winEnd),
    queryFn: () => sourceApi.regionPeaks(clip.source_id, winStart, winEnd, 600),
    staleTime: Infinity,
  })
  const applyRange = (r: { start: number; end: number }) => {
    setRange(r)
    setStartText(formatPrecise(r.start))
    setEndText(formatPrecise(r.end))
  }
  const save = useMutation({
    mutationFn: () => speakerApi.patchClip(clip.id, { start: range.start, end: range.end }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
      onDone()
    },
  })
  const commit = (which: 'start' | 'end', text: string) => {
    const v = parseClock(text)
    if (v == null) {
      setStartText(formatPrecise(range.start))
      setEndText(formatPrecise(range.end))
      return
    }
    applyRange(which === 'start' ? { ...range, start: Math.min(v, range.end - 0.5) } : { ...range, end: Math.max(v, range.start + 0.5) })
  }
  const len = range.end - range.start
  const srcTrack = source ? sourceTrack(source) : null
  const playing = srcTrack && player.isCurrent(srcTrack.id)
  return (
    <div className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="clip-trimmer">
      {peaks.isPending ? <Spinner label="Wellenform wird geladen …" /> : null}
      {peaks.error ? <ErrorBox error={peaks.error} compact onRetry={() => void peaks.refetch()} /> : null}
      {peaks.data ? (
        <RegionWaveform
          peaks={peaks.data.peaks}
          offset={winStart}
          windowDuration={winEnd - winStart}
          start={range.start}
          end={range.end}
          color={color}
          position={playing ? t : null}
          onChange={(s, e) => applyRange({ start: s, end: e })}
          label="Ausschnitt der Quelle mit verschiebbarer Hörprobe"
        />
      ) : null}
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs">
          <span className="hw-label">Anfang</span>
          <Input
            value={startText}
            onChange={(e) => setStartText(e.target.value)}
            onBlur={(e) => commit('start', e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && commit('start', (e.target as HTMLInputElement).value)}
            className="w-28 font-mono"
            aria-label="Anfang der Hörprobe"
          />
        </label>
        <label className="text-xs">
          <span className="hw-label">Ende</span>
          <Input
            value={endText}
            onChange={(e) => setEndText(e.target.value)}
            onBlur={(e) => commit('end', e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && commit('end', (e.target as HTMLInputElement).value)}
            className="w-28 font-mono"
            aria-label="Ende der Hörprobe"
          />
        </label>
        <p className={cn('pb-2 text-xs', len < 3 || len > 30 ? 'text-warning' : 'text-muted')}>
          Länge {formatNumber(len, 1)} s{len < 3 ? ' – eher zu kurz' : len > 30 ? ' – eher zu lang' : ''}
        </p>
        <div className="flex-1" />
        <Button
          size="sm"
          variant="secondary"
          icon={<Play className="size-3.5" aria-hidden />}
          disabled={!srcTrack}
          onClick={() => srcTrack && player.playAt(srcTrack, range.start, range.end)}
        >
          Bereich anhören
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Abbrechen
        </Button>
        <Button size="sm" variant="primary" loading={save.isPending} onClick={() => save.mutate()}>
          Zuschnitt speichern
        </Button>
      </div>
      <p className="text-xs text-subtle">Ziehe den farbigen Bereich oder seine Ränder. Der Referenztext wird beim Speichern neu aus dem Transkript übernommen, falls du ihn nicht selbst geändert hast.</p>
      {save.error ? <ErrorBox error={save.error} compact onRetry={() => save.mutate()} /> : null}
    </div>
  )
}

function RefText({ clip }: { clip: Clip }) {
  const save = useSave()
  const [text, setText] = useState(clip.ref_text)
  const [dirty, setDirty] = useState(false)
  const [seen, setSeen] = useState(clip.ref_text)
  const timer = useRef<number | null>(null)
  if (seen !== clip.ref_text) {
    setSeen(clip.ref_text)
    if (!dirty) setText(clip.ref_text)
  }
  const commit = async (value: string) => {
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = null
    if (value.trim() === clip.ref_text.trim()) {
      setDirty(false)
      return
    }
    await save.run(`clip-text:${clip.id}`, async () => {
      await speakerApi.patchClip(clip.id, { ref_text: value })
      setDirty(false)
    })
  }
  return (
    <label className="block">
      <span className="sr-only">Referenztext der Hörprobe</span>
      <Textarea
        value={text}
        rows={2}
        className="min-h-[3rem] text-sm"
        onChange={(e) => {
          setText(e.target.value)
          setDirty(true)
          const v = e.target.value
          if (timer.current) window.clearTimeout(timer.current)
          timer.current = window.setTimeout(() => void commit(v), 900)
        }}
        onBlur={(e) => void commit(e.target.value)}
        aria-label="Referenztext (exakt Gesprochenes)"
        data-testid="clip-ref-text"
      />
    </label>
  )
}

export function ClipRow({
  projectId,
  clip,
  speaker,
  source,
}: {
  projectId: string
  clip: Clip
  speaker: Speaker
  source: Source | undefined
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const player = usePlayer()
  const [trim, setTrim] = useState(false)
  const [del, setDel] = useState(false)
  const track = clipTrack(clip, speaker)
  const isPlaying = player.isCurrent(track.id) && player.playing
  const fav = useMutation({
    mutationFn: () => speakerApi.patchClip(clip.id, { favorite: !clip.favorite }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.speakers(projectId) }),
    onError: (e) => toast.error(isApiError(e) ? e.message : 'Speichern fehlgeschlagen'),
  })
  return (
    <li className="space-y-2 rounded-xl border border-line bg-surface-1 p-3" data-testid="clip">
      <div className="flex flex-wrap items-center gap-2">
        <IconButton
          label={isPlaying ? 'Hörprobe anhalten' : 'Hörprobe abspielen'}
          variant="secondary"
          size="sm"
          onClick={() => (isPlaying ? player.pause() : player.load(track, { autoplay: true }))}
        >
          {isPlaying ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
        </IconButton>
        <span className="font-mono text-xs text-muted tabular-nums">
          {formatPrecise(clip.start)} – {formatPrecise(clip.end)}
        </span>
        <Badge>{formatNumber(clip.duration, 1)} s</Badge>
        <Badge tone={clip.score >= 0.7 ? 'success' : clip.score >= 0.45 ? 'neutral' : 'warning'} title="Eignung als Referenz (Lautstärke, Ruhe, Länge, Eindeutigkeit)">
          Eignung {Math.round(clip.score * 100)} %
        </Badge>
        {clip.manual ? <Badge tone="info">Manuell</Badge> : null}
        <div className="flex-1" />
        <IconButton
          size="sm"
          label={clip.favorite ? 'Favorit entfernen' : 'Als Favorit markieren'}
          aria-pressed={clip.favorite}
          onClick={() => fav.mutate()}
          loading={fav.isPending}
        >
          <Star className={cn('size-4', clip.favorite && 'fill-warning text-warning')} aria-hidden />
        </IconButton>
        <IconButton size="sm" label="Hörprobe zuschneiden" aria-pressed={trim} onClick={() => setTrim((v) => !v)}>
          <Scissors className="size-4" aria-hidden />
        </IconButton>
        <IconButton size="sm" label="Hörprobe löschen" onClick={() => setDel(true)}>
          <Trash2 className="size-4" aria-hidden />
        </IconButton>
      </div>
      {clip.warnings.length ? (
        <ul className="flex flex-wrap gap-1.5" aria-label="Hinweise zur Hörprobe">
          {clip.warnings.map((w) => (
            <li key={w} className="max-w-full">
              <Badge tone="warning" wrap icon={<AlertTriangle className="mt-1 size-3 shrink-0" aria-hidden />}>
                {w}
              </Badge>
            </li>
          ))}
        </ul>
      ) : null}
      <RefText clip={clip} />
      {trim ? <ClipTrimmer projectId={projectId} clip={clip} source={source} color={speaker.color} onDone={() => setTrim(false)} /> : null}
      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title="Hörprobe löschen?"
        confirmLabel="Löschen"
        danger
        onConfirm={async () => {
          await speakerApi.deleteClip(clip.id)
          await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
        }}
      >
        <p>Die Hörprobe {formatPrecise(clip.start)} – {formatPrecise(clip.end)} wird entfernt. Die Quelle bleibt unverändert.</p>
      </ConfirmDialog>
    </li>
  )
}
