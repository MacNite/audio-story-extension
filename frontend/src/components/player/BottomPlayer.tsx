import { useQuery } from '@tanstack/react-query'
import { Download, Gauge, ListMusic, Pause, Play, RotateCcw, RotateCw, X } from 'lucide-react'
import { sourceApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { cn } from '../../lib/cn'
import { downloadUrl } from '../../lib/download'
import { formatClock } from '../../lib/format'
import { IconButton } from '../ui/Button'
import { Menu, MenuContent, MenuItem, MenuLabel, MenuTrigger } from '../ui/Menu'
import { PLAYBACK_RATES, usePlayer, usePlayerTime } from './PlayerContext'
import { PlayerWaveform } from './Waveform'

function TimeDisplay({ duration }: { duration: number }) {
  const t = usePlayerTime()
  return (
    <span className="text-xs text-muted tabular-nums" data-testid="player-time">
      {formatClock(t)} / {formatClock(duration)}
    </span>
  )
}

function SeekSlider({ duration, onSeek }: { duration: number; onSeek: (t: number) => void }) {
  const t = usePlayerTime()
  return (
    <input
      type="range"
      min={0}
      max={Math.max(duration, 0.1)}
      step={0.1}
      value={Math.min(t, duration || t)}
      onChange={(e) => onSeek(Number(e.target.value))}
      aria-label="Position"
      aria-valuetext={`${formatClock(t)} von ${formatClock(duration)}`}
      className="h-6 w-full cursor-pointer"
    />
  )
}

function CurrentChapter({ chapters }: { chapters: { title: string; start: number }[] }) {
  const t = usePlayerTime()
  let cur = chapters[0]
  for (const c of chapters) if (c.start <= t + 0.05) cur = c
  return cur ? <span className="truncate">{cur.title}</span> : null
}

/** Dauerhafter Player am unteren Rand: Wiedergabe, Position, Kapitel, Geschwindigkeit. */
export function BottomPlayer({ alwaysVisible }: { alwaysVisible?: boolean }) {
  const p = usePlayer()
  const { track } = p
  const peaksId = track?.peaksSourceId
  const peaks = useQuery({
    queryKey: qk.peaks(peaksId ?? '-'),
    queryFn: () => sourceApi.peaks(peaksId as string),
    enabled: !!peaksId,
    staleTime: 60 * 60 * 1000,
    retry: 1,
  })
  if (!track && !alwaysVisible) return null
  const duration = p.duration || track?.duration || peaks.data?.duration || 0
  const chapters = track?.chapters ?? []
  const download = track ? downloadUrl(track.url, track.download) : null
  const back = () => p.seek(Math.max(0, (p.audio?.currentTime ?? 0) - 10))
  const fwd = () => p.seek((p.audio?.currentTime ?? 0) + 10)
  return (
    <section
      aria-label="Audio-Player"
      data-testid="player"
      className="border-t border-line bg-surface-1/95 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] backdrop-blur supports-[backdrop-filter]:bg-surface-1/85 md:px-5"
    >
      <div className="mx-auto flex max-w-[1800px] items-center gap-2 md:gap-4">
        <div className="flex items-center gap-1">
          <IconButton label="10 Sekunden zurück" size="sm" onClick={back} disabled={!track} className="hidden sm:inline-flex">
            <RotateCcw className="size-4" aria-hidden />
          </IconButton>
          <IconButton
            label={p.playing ? 'Pause' : 'Wiedergabe'}
            variant="primary"
            size="md"
            className="rounded-full"
            onClick={p.toggle}
            disabled={!track}
            data-testid="player-toggle"
          >
            {p.playing ? <Pause className="size-5" aria-hidden /> : <Play className="size-5 translate-x-[1px]" aria-hidden />}
          </IconButton>
          <IconButton label="10 Sekunden vor" size="sm" onClick={fwd} disabled={!track} className="hidden sm:inline-flex">
            <RotateCw className="size-4" aria-hidden />
          </IconButton>
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <p className="truncate text-sm font-semibold" data-testid="player-title">
              {track ? track.title : 'Nichts ausgewählt'}
            </p>
            {track?.subtitle ? <p className="hidden truncate text-xs text-muted sm:block">{track.subtitle}</p> : null}
            <span className="ml-auto shrink-0">{track ? <TimeDisplay duration={duration} /> : null}</span>
          </div>
          {track ? (
            peaks.data && p.audio && peaks.data.peaks.length ? (
              <div className="mt-1 hidden md:block">
                <PlayerWaveform
                  media={p.audio}
                  url={track.url}
                  peaks={peaks.data.peaks}
                  duration={peaks.data.duration}
                  label={`Wellenform von ${track.title}`}
                />
              </div>
            ) : null
          ) : (
            <p className="hidden text-xs text-muted sm:block">Quelle, Hörprobe oder Export zum Anhören auswählen.</p>
          )}
          {track && !(peaks.data && peaks.data.peaks.length) ? <SeekSlider duration={duration} onSeek={p.seek} /> : null}
          {track && peaks.data && peaks.data.peaks.length ? (
            <div className="md:hidden">
              <SeekSlider duration={duration} onSeek={p.seek} />
            </div>
          ) : null}
          {p.error ? (
            <p role="alert" className="text-xs font-medium text-danger">
              {p.error}
            </p>
          ) : null}
          {chapters.length > 1 ? (
            <p className="mt-0.5 flex items-center gap-1 text-xs text-muted">
              <ListMusic className="size-3" aria-hidden />
              <CurrentChapter chapters={chapters} />
            </p>
          ) : null}
        </div>
        <div className="flex items-center gap-1">
          {chapters.length > 1 ? (
            <Menu>
              <MenuTrigger asChild>
                <IconButton label="Kapitel wählen" size="sm" data-testid="player-chapters">
                  <ListMusic className="size-4" aria-hidden />
                </IconButton>
              </MenuTrigger>
              <MenuContent>
                <MenuLabel>Kapitel</MenuLabel>
                {chapters.map((c, i) => (
                  <MenuItem key={`${c.start}-${i}`} onSelect={() => p.seek(c.start)}>
                    <span className="w-12 text-xs text-muted tabular-nums">{formatClock(c.start)}</span>
                    <span className="truncate">{c.title}</span>
                  </MenuItem>
                ))}
              </MenuContent>
            </Menu>
          ) : null}
          <Menu>
            <MenuTrigger asChild>
              <button
                type="button"
                aria-label={`Wiedergabegeschwindigkeit ${p.rate}×`}
                className={cn(
                  'inline-flex h-8 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-muted tabular-nums hover:bg-surface-3 hover:text-fg',
                )}
              >
                <Gauge className="size-3.5" aria-hidden />
                {p.rate.toLocaleString('de-DE')}×
              </button>
            </MenuTrigger>
            <MenuContent>
              <MenuLabel>Geschwindigkeit</MenuLabel>
              {PLAYBACK_RATES.map((r) => (
                <MenuItem key={r} onSelect={() => p.setRate(r)}>
                  {r.toLocaleString('de-DE')}× {r === p.rate ? '✓' : ''}
                </MenuItem>
              ))}
            </MenuContent>
          </Menu>
          {track && download ? (
            <a
              href={download}
              download
              className="inline-flex size-8 items-center justify-center rounded-lg text-muted hover:bg-surface-3 hover:text-fg"
              aria-label={`„${track.title}“ herunterladen`}
              title="Herunterladen"
              data-testid="player-download"
            >
              <Download className="size-4" aria-hidden />
            </a>
          ) : null}
          {track ? (
            <IconButton label="Player schließen" size="sm" onClick={p.stop}>
              <X className="size-4" aria-hidden />
            </IconButton>
          ) : null}
        </div>
      </div>
    </section>
  )
}
