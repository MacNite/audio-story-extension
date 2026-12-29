import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, FileAudio, Pause, Play, RotateCcw, Upload, X } from 'lucide-react'
import { useRef, useState, type DragEvent } from 'react'
import { sourceApi } from '../../../api/endpoints'
import type { UploadInfo } from '../../../api/types'
import { Button, IconButton } from '../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { ProgressBar } from '../../../components/ui/ProgressBar'
import { cn } from '../../../lib/cn'
import { formatBytes, formatPercent, formatRate } from '../../../lib/format'
import { AUDIO_EXTENSIONS, uploadPercent, type UploadItem, type UploadManager } from '../../../lib/upload'

function UploadRow({ item, doneLabel, onPause, onResume, onCancel, onDismiss }: {
  item: UploadItem
  doneLabel: string
  onPause: () => void
  onResume: () => void
  onCancel: () => void
  onDismiss: () => void
}) {
  const pct = uploadPercent(item)
  const stateLabel: Record<UploadItem['state'], string> = {
    pending: 'Wartet …',
    creating: 'Wird vorbereitet …',
    uploading: 'Lädt hoch',
    paused: 'Pausiert',
    completing: 'Wird geprüft (Format, Prüfsumme, Kapitel) …',
    done: doneLabel,
    error: 'Fehler',
    cancelled: 'Abgebrochen',
  }
  return (
    <li className="rounded-xl border border-line bg-surface-2 p-3" data-testid="upload-row" data-state={item.state}>
      <div className="flex items-center gap-3">
        <FileAudio className="size-5 shrink-0 text-subtle" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{item.name}</p>
          <p className="text-xs text-muted">
            {stateLabel[item.state]}
            {item.resumed && item.state !== 'done' ? ' · fortgesetzt' : ''} · {formatBytes(item.sent)} von {formatBytes(item.size)}
            {item.state === 'uploading' ? ` · ${formatRate(item.speed)}` : ''}
          </p>
        </div>
        <span className="text-sm font-semibold tabular-nums">{formatPercent(pct)}</span>
        <div className="flex gap-1">
          {item.state === 'uploading' || item.state === 'pending' || item.state === 'creating' ? (
            <IconButton label={`${item.name} pausieren`} size="sm" onClick={onPause}>
              <Pause className="size-4" aria-hidden />
            </IconButton>
          ) : null}
          {item.state === 'paused' || item.state === 'error' ? (
            <IconButton label={item.state === 'error' ? `${item.name} erneut versuchen` : `${item.name} fortsetzen`} size="sm" onClick={onResume}>
              {item.state === 'error' ? <RotateCcw className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
            </IconButton>
          ) : null}
          {item.state !== 'done' && item.state !== 'cancelled' && item.state !== 'completing' ? (
            <IconButton label={`${item.name} abbrechen`} size="sm" onClick={onCancel}>
              <X className="size-4" aria-hidden />
            </IconButton>
          ) : (
            <IconButton label="Aus der Liste entfernen" size="sm" onClick={onDismiss} disabled={item.state === 'completing'}>
              <X className="size-4" aria-hidden />
            </IconButton>
          )}
        </div>
      </div>
      <ProgressBar
        className="mt-2"
        value={pct}
        label={`Upload ${item.name}`}
        indeterminate={item.state === 'completing'}
        tone={item.state === 'error' ? 'danger' : item.state === 'paused' ? 'warning' : item.state === 'done' ? 'success' : 'accent'}
      />
      {item.error ? <ErrorBox className="mt-2" compact message={item.error.message} hint={item.error.hint} onRetry={onResume} /> : null}
    </li>
  )
}

export function DropZone({
  onFiles,
  disabled,
  title,
  inputLabel,
  testId = 'dropzone',
  inputTestId = 'file-input',
}: {
  onFiles: (files: File[]) => void
  disabled?: boolean
  title: string
  inputLabel: string
  testId?: string
  inputTestId?: string
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const handleDrop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    onFiles(Array.from(e.dataTransfer.files))
  }
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={handleDrop}
      className={cn(
        'flex flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors',
        over ? 'border-accent bg-accent-soft/60' : 'border-line-strong bg-surface-1',
      )}
      data-testid={testId}
    >
      <Upload className="size-8 text-subtle" aria-hidden />
      <div>
        <p className="font-display text-lg font-semibold">{title}</p>
        <p className="mt-1 text-sm text-muted">
          {AUDIO_EXTENSIONS.map((e) => e.toUpperCase()).join(', ')} · ohne Kopierschutz · große Dateien werden in Teilen übertragen und
          lassen sich nach Abbruch fortsetzen.
        </p>
      </div>
      <Button variant="secondary" icon={<FileAudio className="size-4" aria-hidden />} onClick={() => inputRef.current?.click()} disabled={disabled}>
        Dateien auswählen …
      </Button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={`${AUDIO_EXTENSIONS.map((e) => `.${e}`).join(',')},audio/*`}
        className="sr-only"
        aria-label={inputLabel}
        data-testid={inputTestId}
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []))
          e.target.value = ''
        }}
      />
    </div>
  )
}

export function InterruptedUploads({
  open,
  localIds,
  queryKey,
}: {
  open: UploadInfo[]
  localIds: Set<string>
  queryKey: readonly unknown[]
}) {
  const qc = useQueryClient()
  const discard = useMutation({
    mutationFn: (id: string) => sourceApi.abortUpload(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey }),
  })
  const list = open.filter((u) => !localIds.has(u.id))
  if (!list.length) return null
  return (
    <Notice tone="warning" icon={<AlertTriangle className="size-4" aria-hidden />} title="Unterbrochene Uploads">
      <p>Wähle dieselbe Datei erneut aus, um an der gespeicherten Stelle fortzusetzen.</p>
      <ul className="mt-2 space-y-1.5">
        {list.map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{u.filename}</span>
            <span className="text-xs text-muted">
              {formatBytes(u.offset)} von {formatBytes(u.size)} ({formatPercent((u.offset / Math.max(1, u.size)) * 100)})
            </span>
            <Button size="sm" variant="ghost" loading={discard.isPending && discard.variables === u.id} onClick={() => discard.mutate(u.id)}>
              Verwerfen
            </Button>
          </li>
        ))}
      </ul>
    </Notice>
  )
}

/** Liste der laufenden und abgeschlossenen Uploads dieser Sitzung. */
export function UploadList({
  items,
  manager,
  doneLabel,
  onChanged,
}: {
  items: UploadItem[]
  manager: UploadManager
  doneLabel: string
  onChanged: () => void
}) {
  if (!items.length) return null
  return (
    <section aria-label="Uploads">
      <ul className="space-y-2">
        {items.map((it) => (
          <UploadRow
            key={it.key}
            item={it}
            doneLabel={doneLabel}
            onPause={() => manager.pause(it.key)}
            onResume={() => manager.resume(it.key)}
            onCancel={() => void manager.cancel(it.key).then(onChanged)}
            onDismiss={() => manager.dismiss(it.key)}
          />
        ))}
      </ul>
    </section>
  )
}
