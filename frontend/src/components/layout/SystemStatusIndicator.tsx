import * as Popover from '@radix-ui/react-popover'
import { useQuery } from '@tanstack/react-query'
import { Activity, HardDrive } from 'lucide-react'
import { Link } from 'react-router'
import { systemApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import type { SystemStatus } from '../../api/types'
import { cn } from '../../lib/cn'
import { formatBytes } from '../../lib/format'

export const WORKERS: { role: string; label: string; fix: string }[] = [
  { role: 'worker', label: 'Allgemeiner Worker (Analyse, Export)', fix: 'Container „worker“ starten.' },
  { role: 'worker-asr', label: 'Transkription & Sprecheranalyse', fix: 'Container „worker-asr“ starten und Logs prüfen.' },
  { role: 'worker-tts', label: 'Sprachsynthese', fix: 'Container „worker-tts“ starten und Logs prüfen.' },
]

export function systemHealth(s: SystemStatus | undefined): 'ok' | 'warn' | 'down' | 'unknown' {
  if (!s) return 'unknown'
  const missing = WORKERS.filter((w) => !s.workers?.[w.role]).length
  if (missing === WORKERS.length) return 'down'
  if (missing > 0 || s.test_mode_mismatch?.length || !s.ffmpeg) return 'warn'
  return 'ok'
}

export function SystemStatusIndicator() {
  const { data, error } = useQuery({
    queryKey: qk.systemStatus,
    queryFn: systemApi.status,
    refetchInterval: 30_000,
  })
  const health = error ? 'down' : systemHealth(data)
  const label =
    health === 'ok'
      ? 'System bereit'
      : health === 'warn'
        ? 'Eingeschränkt'
        : health === 'down'
          ? 'Worker offline'
          : 'Status wird geprüft'
  const dot =
    health === 'ok' ? 'bg-success' : health === 'warn' ? 'bg-warning' : health === 'down' ? 'bg-danger' : 'bg-subtle'
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          className="inline-flex h-9 items-center gap-2 rounded-lg px-2.5 text-xs font-medium text-muted hover:bg-surface-3 hover:text-fg"
          aria-label={`Systemstatus: ${label}`}
          data-testid="system-status"
          data-health={health}
        >
          <span className={cn('size-2 rounded-full', dot, health !== 'ok' && 'animate-pulse-soft')} aria-hidden />
          <span className="hidden lg:inline">{label}</span>
          <Activity className="size-3.5 lg:hidden" aria-hidden />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={6}
          className="z-[60] w-[min(92vw,360px)] rounded-xl border border-line bg-surface-1 p-4 shadow-card animate-fade-in"
        >
          <p className="font-display text-base font-semibold">Systemstatus</p>
          {error ? <p className="mt-2 text-sm text-danger">Status nicht abrufbar – API erreichbar?</p> : null}
          <ul className="mt-3 space-y-2.5">
            {WORKERS.map((w) => {
              const info = data?.workers?.[w.role]
              return (
                <li key={w.role} className="text-sm">
                  <div className="flex items-center gap-2">
                    <span className={cn('size-2 rounded-full', info ? 'bg-success' : 'bg-danger')} aria-hidden />
                    <span className="flex-1">{w.label}</span>
                    <span className={cn('text-xs font-semibold', info ? 'text-success' : 'text-danger')}>
                      {info ? 'online' : 'offline'}
                    </span>
                  </div>
                  {!info && data ? (
                    <p className="mt-0.5 pl-4 text-xs text-muted">
                      Aufträge dieser Art warten, bis der Worker läuft. {w.fix}
                    </p>
                  ) : null}
                </li>
              )
            })}
          </ul>
          {data?.test_mode_mismatch?.length ? (
            <p className="mt-3 rounded-lg bg-danger-soft px-2.5 py-1.5 text-xs text-danger">
              Testmodus-Konflikt: {data.test_mode_mismatch.join(', ')} läuft in einem anderen Modus als die API.
            </p>
          ) : null}
          {data && !data.ffmpeg ? (
            <p className="mt-3 rounded-lg bg-warning-soft px-2.5 py-1.5 text-xs text-warning">FFmpeg fehlt im API-Container.</p>
          ) : null}
          {data ? (
            <p className="mt-3 flex items-center gap-2 text-xs text-muted">
              <HardDrive className="size-3.5" aria-hidden /> Frei: {formatBytes(data.disk.free)} von {formatBytes(data.disk.total)} · Version{' '}
              {data.version}
            </p>
          ) : null}
          <Link to="/einrichtung" className="mt-3 inline-block text-sm font-medium text-accent-text hover:underline">
            Zur Einrichtung
          </Link>
          <Popover.Arrow className="fill-surface-1" />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
