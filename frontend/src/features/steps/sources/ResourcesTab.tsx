import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragEndEvent } from '@dnd-kit/core'
import { SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, Download, GripVertical, HardDrive, Music2, Play, RefreshCw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { resourceApi, resourceKeys, type AudioResource, type Placement, type ResourceList, type ResourcePatch } from '../../../api/resources'
import type { DiskStatus } from '../../../api/types'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select, Switch } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useSave } from '../../../hooks/useSave'
import { useSynced } from '../../../hooks/useSynced'
import { useUploads } from '../../../hooks/useUploads'
import { cn } from '../../../lib/cn'
import { formatBytes, formatDateTime, formatNumber, formatPrecise, plural } from '../../../lib/format'
import { AUDIO_EXTENSIONS, isAllowedAudio } from '../../../lib/upload'
import { resourceTrack } from '../resources/cueLogic'
import { DropZone, InterruptedUploads, UploadList } from './UploadParts'

/** Textfeld, das beim Verlassen oder mit Enter speichert. */
function SavedInput({
  value,
  label,
  onSave,
  required,
  maxLength = 300,
  help,
  type = 'text',
  className,
  testId,
}: {
  value: string
  label: string
  onSave: (v: string) => void
  required?: boolean
  maxLength?: number
  help?: string
  type?: string
  className?: string
  testId?: string
}) {
  const [text, setText] = useSynced(value)
  return (
    <Field label={label} help={help} className={className}>
      {({ id, describedBy }) => (
        <Input
          id={id}
          aria-describedby={describedBy}
          type={type}
          value={text}
          maxLength={maxLength}
          data-testid={testId}
          onChange={(e) => setText(e.target.value)}
          onBlur={() => {
            const v = text.trim()
            if (required && !v) setText(value)
            else if (v !== value) onSave(v)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.currentTarget.blur()
          }}
        />
      )}
    </Field>
  )
}

function StatusBadge({ r }: { r: AudioResource }) {
  if (r.file_missing || r.status === 'error') return <Badge tone="danger">Nicht verwendbar</Badge>
  if (r.status === 'checking') return <Badge tone="accent">Wird geprüft …</Badge>
  if (!r.rights_confirmed_at) return <Badge tone="warning">Rechte bestätigen</Badge>
  if (r.license_problem) return <Badge tone="warning">Lizenz prüfen</Badge>
  return (
    <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden />}>
      Bereit
    </Badge>
  )
}

function ResourceCard({
  r,
  data,
  index,
  count,
  projectId,
  onMove,
  onDelete,
}: {
  r: AudioResource
  data: ResourceList
  index: number
  count: number
  projectId: string
  onMove: (dir: -1 | 1) => void
  onDelete: () => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: r.id })
  const qc = useQueryClient()
  const save = useSave()
  const player = usePlayer()
  const [error, setError] = useState<unknown>(null)
  const apply = (field: string, fn: () => Promise<AudioResource>) =>
    void save.run(`resource:${r.id}:${field}`, async () => {
      setError(null)
      try {
        const next = await fn()
        await qc.cancelQueries({ queryKey: resourceKeys.list(projectId) })
        qc.setQueryData<ResourceList>(resourceKeys.list(projectId), (prev) =>
          prev ? { ...prev, resources: prev.resources.map((x) => (x.id === next.id ? next : x)) } : prev,
        )
        void qc.invalidateQueries({ queryKey: ['p', projectId] })
      } catch (err) {
        setError(err)
        throw err
      }
    })
  const patch = (body: ResourcePatch) => apply(Object.keys(body).join(','), () => resourceApi.patch(r.id, body))
  const verify = useMutation({
    mutationFn: () => resourceApi.verify(r.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['p', projectId] }),
  })
  const channels = r.channels === 1 ? 'mono' : r.channels === 2 ? 'stereo' : r.channels ? `${r.channels} Kanäle` : ''
  return (
    <li
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={cn('hw-card p-4 md:p-5', isDragging && 'relative z-10 opacity-90 ring-2 ring-accent')}
      data-testid="resource-card"
      aria-label={`Audioressource ${r.title}`}
    >
      <div className="flex items-start gap-2 md:gap-3">
        <div className="flex flex-col items-center gap-1 pt-1">
          <button
            type="button"
            className="inline-flex size-8 cursor-grab items-center justify-center rounded-lg text-subtle hover:bg-surface-3 hover:text-fg active:cursor-grabbing"
            aria-label={`${r.title} verschieben (ziehen oder Leertaste, dann Pfeiltasten)`}
            {...attributes}
            {...listeners}
          >
            <GripVertical className="size-4" aria-hidden />
          </button>
          <span className="text-xs font-semibold text-subtle tabular-nums">{index + 1}</span>
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="min-w-0 flex-1 basis-40">
              <h3 className="font-display text-lg font-semibold break-words">{r.title}</h3>
              <p className="text-xs break-all text-subtle">{r.original_filename}</p>
            </div>
            <StatusBadge r={r} />
            {!r.enabled ? <Badge>Abgeschaltet</Badge> : null}
            <div className="flex items-center gap-0.5">
              <IconButton label={`${r.title} nach oben`} size="sm" disabled={index === 0} onClick={() => onMove(-1)}>
                <ArrowUp className="size-4" aria-hidden />
              </IconButton>
              <IconButton label={`${r.title} nach unten`} size="sm" disabled={index === count - 1} onClick={() => onMove(1)}>
                <ArrowDown className="size-4" aria-hidden />
              </IconButton>
              <IconButton label={`${r.title} entfernen`} size="sm" onClick={onDelete}>
                <Trash2 className="size-4" aria-hidden />
              </IconButton>
            </div>
          </div>

          {r.status === 'error' || r.file_missing ? (
            <ErrorBox
              compact
              message={r.error ?? 'Die Datei ist nicht lesbar.'}
              hint="Datei erneut prüfen lassen oder entfernen und neu hochladen."
              onRetry={() => verify.mutate()}
              retryLabel="Erneut prüfen"
            />
          ) : null}
          {r.notes.length ? (
            <Notice tone="info" icon={<AlertTriangle className="size-4" aria-hidden />} title="Hinweis zur Datei">
              {r.notes.map((n) => (
                <p key={n}>{n}</p>
              ))}
            </Notice>
          ) : null}

          <p className="text-sm text-muted">
            <span className="font-medium text-fg tabular-nums">{r.duration_s ? formatPrecise(r.duration_s) : '–'}</span> · {r.ext.toUpperCase()}
            {r.codec ? ` · ${r.codec}` : ''}
            {r.sample_rate ? ` · ${formatNumber(r.sample_rate / 1000, 1)} kHz` : ''}
            {channels ? ` · ${channels}` : ''} · {formatBytes(r.size_bytes)}
          </p>

          <div className="grid gap-3 sm:grid-cols-2">
            <SavedInput className="sm:col-span-2" label="Titel" value={r.title} required onSave={(v) => patch({ title: v })} testId="resource-title" />
            <Field label="Typ">
              {({ id }) => (
                <Select id={id} value={r.resource_type} onChange={(e) => patch({ resource_type: e.target.value })} data-testid="resource-type">
                  {data.types.map((t) => (
                    <option key={t.code} value={t.code}>
                      {t.label}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Standardplatzierung">
              {({ id }) => (
                <Select
                  id={id}
                  value={r.default_placement}
                  onChange={(e) => patch({ default_placement: e.target.value as Placement })}
                  data-testid="resource-placement"
                >
                  {data.placements.map((p) => (
                    <option key={p.code} value={p.code}>
                      {p.label}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <Button
              size="sm"
              variant="secondary"
              icon={<Play className="size-3.5" aria-hidden />}
              disabled={r.file_missing || r.status === 'error'}
              onClick={() => player.load(resourceTrack(r), { autoplay: true })}
            >
              Anhören
            </Button>
            <a href={r.download} download className="inline-flex items-center gap-1.5 text-sm text-muted hover:text-fg">
              <Download className="size-3.5" aria-hidden /> Original herunterladen
            </a>
            {r.status !== 'checking' ? (
              <Button size="sm" variant="ghost" icon={<RefreshCw className="size-3.5" aria-hidden />} loading={verify.isPending} onClick={() => verify.mutate()}>
                Erneut prüfen
              </Button>
            ) : null}
            <Switch label="Verwenden" checked={r.enabled} onCheckedChange={(v) => patch({ enabled: v })} />
          </div>
          {verify.error ? <ErrorBox error={verify.error} compact /> : null}

          <div className={cn('rounded-xl border px-3 py-3', r.rights_confirmed_at ? 'border-success/35 bg-success-soft/50' : 'border-warning/40 bg-warning-soft/60')}>
            <Checkbox
              checked={!!r.rights_confirmed_at}
              onCheckedChange={(v) => apply('rights', () => resourceApi.rights(r.id, v))}
              label={data.rights_statement}
              testId="resource-rights"
            />
            <p className="mt-1.5 pl-7 text-xs text-muted">
              {r.rights_confirmed_at
                ? `Bestätigt am ${formatDateTime(r.rights_confirmed_at)}.`
                : 'Ohne diese Bestätigung kann die Datei in keiner Produktion abgespielt werden.'}
            </p>
          </div>

          <details className="rounded-xl border border-line px-3 py-2" open={r.license_problem ? true : undefined}>
            <summary className="cursor-pointer text-sm font-medium">Lizenz und Nachweis: {r.license_code === 'own' ? 'Eigene Datei' : r.license_label}</summary>
            <div className="mt-3 grid gap-3 pb-1 sm:grid-cols-2">
              <Field label="Lizenz">
                {({ id }) => (
                  <Select id={id} value={r.license_code} onChange={(e) => patch({ license_code: e.target.value })} data-testid="resource-license">
                    {data.licenses.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <SavedInput label="Lizenzversion" value={r.license_version} maxLength={10} onSave={(v) => patch({ license_version: v })} />
              <SavedInput label="Urheber" value={r.author} onSave={(v) => patch({ author: v })} />
              <SavedInput label="Herkunft (Webadresse)" type="url" value={r.source_url} maxLength={500} onSave={(v) => patch({ source_url: v })} />
              <SavedInput
                className="sm:col-span-2"
                label="Nachweis oder Notiz"
                value={r.license_note}
                maxLength={2000}
                onSave={(v) => patch({ license_note: v })}
                help="Zum Beispiel Rechnungsnummer oder Wortlaut der Erlaubnis. Erscheint bei besonderen Lizenzen in den Credits."
              />
            </div>
          </details>
          {r.license_problem ? <ErrorBox compact message={r.license_problem} hint="Andere Lizenz angeben, Nachweis ergänzen oder die Datei nicht verwenden." /> : null}
          {error ? <ErrorBox error={error} compact /> : null}
        </div>
      </div>
    </li>
  )
}

export function ResourcesTab({ projectId, disk }: { projectId: string; disk: DiskStatus | undefined }) {
  const qc = useQueryClient()
  const save = useSave()
  const { manager, items } = useUploads(projectId, 'resource')
  const list = useQuery({
    queryKey: resourceKeys.list(projectId),
    queryFn: () => resourceApi.list(projectId),
    // Sicherheitsnetz zusätzlich zu Live-Ereignissen, solange eine Prüfung läuft
    refetchInterval: (q) => (q.state.data?.resources.some((r) => r.status === 'checking') ? 3000 : false),
  })
  const openUploads = useQuery({ queryKey: resourceKeys.uploads(projectId), queryFn: () => resourceApi.openUploads(projectId) })
  const [type, setType] = useState('intro')
  const [rejected, setRejected] = useState<string[]>([])
  const [toDelete, setToDelete] = useState<AudioResource | null>(null)
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )
  const resources = list.data?.resources ?? []
  const refresh = () => qc.invalidateQueries({ queryKey: ['p', projectId] })
  const addFiles = (files: File[]) => {
    const ok = files.filter((f) => isAllowedAudio(f.name))
    setRejected(files.filter((f) => !isAllowedAudio(f.name)).map((f) => f.name))
    if (ok.length) manager.add(ok, type)
  }
  const reorder = (ids: string[]) => {
    qc.setQueryData<ResourceList>(resourceKeys.list(projectId), (prev) =>
      prev ? { ...prev, resources: ids.map((id) => prev.resources.find((r) => r.id === id)!).filter(Boolean) } : prev,
    )
    void save.run('resource-order', async () => {
      try {
        await resourceApi.order(projectId, ids)
      } finally {
        void refresh()
      }
    })
  }
  const onDragEnd = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return
    const ids = resources.map((r) => r.id)
    reorder(arrayMove(ids, ids.indexOf(String(e.active.id)), ids.indexOf(String(e.over.id))))
  }
  const pending = items.filter((i) => !['done', 'cancelled'].includes(i.state)).reduce((a, i) => a + (i.size - i.sent), 0)
  const usage = toDelete?.usage

  return (
    <>
      <Notice tone="info" icon={<Music2 className="size-4" aria-hidden />} title="Intros, Titelmusik, Trenner und Outros – freiwillig">
        Diese Dateien werden nicht transkribiert, nicht ausgewertet und nie zum Klonen von Stimmen verwendet. Sie laufen vollständig, unverändert
        und in Originallautstärke zwischen den gesprochenen Teilen – unabhängig vom Soundstudio. Wo sie erklingen, legst du hier als Vorgabe
        und genauer in Schritt 5 und 7 fest.
      </Notice>

      <Field label="Typ für neue Dateien" help="Bestimmt die Standardplatzierung; beides lässt sich danach je Datei ändern." className="max-w-sm">
        {({ id, describedBy }) => (
          <Select id={id} aria-describedby={describedBy} value={type} onChange={(e) => setType(e.target.value)} data-testid="resource-upload-type">
            {(list.data?.types ?? []).map((t) => (
              <option key={t.code} value={t.code}>
                {t.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <DropZone
        onFiles={addFiles}
        disabled={!list.data}
        title="Audioressourcen hierher ziehen"
        inputLabel="Audioressourcen auswählen"
        testId="resource-dropzone"
        inputTestId="resource-file-input"
      />
      {rejected.length ? (
        <ErrorBox
          compact
          message={`Nicht unterstützt: ${rejected.join(', ')}`}
          hint={`Erlaubt sind ${AUDIO_EXTENSIONS.map((e) => e.toUpperCase()).join(', ')} ohne Kopierschutz.`}
        />
      ) : null}
      {disk && disk.free < pending * 2 ? (
        <Notice tone="warning" icon={<HardDrive className="size-4" aria-hidden />} title="Wenig freier Speicher">
          Frei: {formatBytes(disk.free)}. Der Upload benötigt noch {formatBytes(pending)}.
        </Notice>
      ) : null}
      {openUploads.data ? (
        <InterruptedUploads
          open={openUploads.data}
          localIds={new Set(items.map((i) => i.uploadId).filter(Boolean) as string[])}
          queryKey={resourceKeys.uploads(projectId)}
        />
      ) : null}
      <UploadList items={items} manager={manager} doneLabel="Hochgeladen – technische Prüfung gestartet" onChanged={() => void refresh()} />

      <section aria-labelledby="resources-title" className="space-y-3">
        <h2 id="resources-title" className="font-display text-xl font-semibold">
          Audioressourcen {resources.length ? <span className="text-base text-muted">({resources.length})</span> : null}
        </h2>
        {resources.length > 1 ? (
          <p className="text-sm text-muted">
            Die Reihenfolge gilt, wenn mehrere Dateien an derselben Stelle laufen. In Schritt 5 und 7 lässt sie sich je Stelle ändern.
          </p>
        ) : null}
        {list.isPending ? <Spinner label="Audioressourcen werden geladen …" /> : null}
        {list.error ? <ErrorBox error={list.error} onRetry={() => void list.refetch()} /> : null}
        {list.data && !resources.length ? (
          <EmptyState icon={<Music2 className="size-8" aria-hidden />} title="Keine Audioressourcen">
            Sie sind nicht nötig. Lade hier Dateien hoch, wenn dein Hörbuch zum Beispiel ein Intro oder Trenner bekommen soll.
          </EmptyState>
        ) : null}
        {list.data ? (
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
            <SortableContext items={resources.map((r) => r.id)} strategy={verticalListSortingStrategy}>
              <ol className="space-y-4" aria-label="Audioressourcen in Reihenfolge">
                {resources.map((r, i) => (
                  <ResourceCard
                    key={r.id}
                    r={r}
                    data={list.data}
                    index={i}
                    count={resources.length}
                    projectId={projectId}
                    onMove={(dir) =>
                      reorder(
                        arrayMove(
                          resources.map((x) => x.id),
                          i,
                          i + dir,
                        ),
                      )
                    }
                    onDelete={() => setToDelete(r)}
                  />
                ))}
              </ol>
            </SortableContext>
          </DndContext>
        ) : null}
      </section>

      <ConfirmDialog
        open={!!toDelete}
        onOpenChange={(o) => !o && setToDelete(null)}
        title={`„${toDelete?.title ?? ''}“ entfernen?`}
        confirmLabel="Audioressource entfernen"
        danger
        onConfirm={async () => {
          if (!toDelete) return
          // Verwendungen nur dann mit entfernen, wenn sie hier auch genannt wurden
          await resourceApi.remove(toDelete.id, !!(toDelete.usage.cues || toDelete.usage.productions))
          await refresh()
        }}
      >
        {usage?.cues ? (
          <p className="font-medium text-fg">
            Wird noch verwendet: {plural(usage.cues, 'Einzelplatzierung', 'Einzelplatzierungen')} in{' '}
            {usage.versions.map((v) => `Version ${v.number}`).join(', ')}. Diese Platzierungen werden mit entfernt.
          </p>
        ) : null}
        <p>Die Datei wird aus der Bibliothek dieses Projekts entfernt und künftig nicht mehr abgespielt.</p>
        {usage?.productions ? (
          <p>
            {plural(usage.productions, 'Produktion verwendet', 'Produktionen verwenden')} die Datei. Sie bleiben vollständig; das Original wird
            dafür weiter aufbewahrt.
          </p>
        ) : null}
      </ConfirmDialog>
    </>
  )
}
