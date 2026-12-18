import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BookAudio, Clock, ImagePlus, Loader2, Lock, MoreHorizontal, Pencil, Plus, Trash2, UsersRound, Waves } from 'lucide-react'
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { errorMessage } from '../../api/client'
import { media, projectApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import type { Project, ProjectKind, ProjectVisibility } from '../../api/types'
import { Badge, StepStatusBadge } from '../../components/ui/Badge'
import { Button, IconButton } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Dialog } from '../../components/ui/Dialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Segmented, Textarea } from '../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../../components/ui/Menu'
import { PageSpinner } from '../../components/ui/Spinner'
import { useToast } from '../../components/ui/Toast'
import { useLiveEvents } from '../../hooks/useLiveEvents'
import { stepPath } from '../project/steps'
import { VisibilityBadge } from './VisibilityBadge'
import { VISIBILITY_OPTIONS } from './visibility'
import { formatBytes, formatDuration, formatRelative, plural } from '../../lib/format'

function initials(title: string): string {
  return (
    title
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((w) => w[0]?.toUpperCase() ?? '')
      .join('') || 'H'
  )
}

function hue(s: string): number {
  let h = 0
  for (const ch of s) h = (h * 31 + ch.charCodeAt(0)) % 360
  return h
}

function Cover({ project }: { project: Project }) {
  const [broken, setBroken] = useState(false)
  if (project.has_cover && !broken) {
    return (
      <img
        src={media.cover(project.id, project.updated_at)}
        alt={`Cover von „${project.title}“`}
        className="h-full w-full object-cover"
        onError={() => setBroken(true)}
      />
    )
  }
  const h = hue(project.id)
  return (
    <div
      className="flex h-full w-full items-center justify-center"
      style={{
        background: `radial-gradient(120% 120% at 15% 10%, hsl(${h} 30% 34%) 0%, hsl(${(h + 40) % 360} 22% 18%) 55%, hsl(${(h + 80) % 360} 18% 12%) 100%)`,
      }}
      aria-hidden
    >
      <span className="font-display text-4xl font-semibold text-white/85">{initials(project.title)}</span>
    </div>
  )
}

function ProjectCard({
  project,
  onDelete,
  onRename,
}: {
  project: Project
  onDelete: (p: Project) => void
  onRename: (p: Project) => void
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const toast = useToast()
  const fileRef = useRef<HTMLInputElement>(null)
  const cover = useMutation({
    mutationFn: (file: File) => projectApi.uploadCover(project.id, file),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.projects })
      toast.success('Cover gespeichert')
    },
    onError: (err) => {
      const e = errorMessage(err)
      toast.error(e.message, e.hint)
    },
  })
  const visibility = useMutation({
    mutationFn: (v: ProjectVisibility) => projectApi.patch(project.id, { visibility: v }),
    onSuccess: (p) => {
      void qc.invalidateQueries({ queryKey: qk.projects })
      void qc.invalidateQueries({ queryKey: qk.project(project.id) })
      toast.success(p.visibility === 'shared' ? 'Projekt für alle Benutzer freigegeben' : 'Projekt ist jetzt privat')
    },
    onError: (err) => {
      const e = errorMessage(err)
      toast.error(e.message, e.hint)
    },
  })
  const step = project.current_step
  const target = stepPath(project.id, step?.n ?? project.last_step ?? 1)
  return (
    <article className="hw-card group flex flex-col overflow-hidden" data-testid="project-card" aria-label={`Projekt ${project.title}`}>
      <div className="relative aspect-[16/9] overflow-hidden bg-surface-3">
        <Cover project={project} />
        {project.active_jobs ? (
          <span className="absolute top-3 left-3 inline-flex items-center gap-1.5 rounded-full bg-black/60 px-2.5 py-1 text-xs font-semibold text-white">
            <Loader2 className="size-3 animate-spin" aria-hidden />
            {plural(project.active_jobs, 'Auftrag läuft', 'Aufträge laufen')}
          </span>
        ) : null}
        <div className="absolute top-2 right-2">
          <Menu>
            <MenuTrigger asChild>
              <IconButton label={`Aktionen für ${project.title}`} size="sm" className="bg-black/50 text-white hover:bg-black/70">
                <MoreHorizontal className="size-4" aria-hidden />
              </IconButton>
            </MenuTrigger>
            <MenuContent>
              <MenuItem icon={<Pencil className="size-4" aria-hidden />} onSelect={() => onRename(project)}>
                Umbenennen
              </MenuItem>
              <MenuItem icon={<ImagePlus className="size-4" aria-hidden />} onSelect={() => fileRef.current?.click()}>
                Cover hochladen …
              </MenuItem>
              {project.can_manage && project.visibility === 'private' ? (
                <MenuItem icon={<UsersRound className="size-4" aria-hidden />} onSelect={() => visibility.mutate('shared')}>
                  Für alle Benutzer freigeben
                </MenuItem>
              ) : null}
              {project.is_owner && project.visibility === 'shared' ? (
                <MenuItem icon={<Lock className="size-4" aria-hidden />} onSelect={() => visibility.mutate('private')}>
                  Nur für mich sichtbar machen
                </MenuItem>
              ) : null}
              {project.can_manage ? (
                <>
                  <MenuSeparator />
                  <MenuItem danger icon={<Trash2 className="size-4" aria-hidden />} onSelect={() => onDelete(project)}>
                    Projekt löschen …
                  </MenuItem>
                </>
              ) : null}
            </MenuContent>
          </Menu>
          <input
            ref={fileRef}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="hidden"
            aria-label="Coverbild wählen"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) cover.mutate(f)
              e.target.value = ''
            }}
          />
        </div>
      </div>
      <div className="flex flex-1 flex-col gap-3 p-4">
        <div>
          <h2 className="line-clamp-2 font-display text-xl font-semibold">{project.title}</h2>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            <VisibilityBadge project={project} />
            {project.kind === 'radio_play' ? (
              <Badge tone="accent" icon={<Waves className="size-3" aria-hidden />}>
                Hörspiel
              </Badge>
            ) : null}
          </div>
          {project.description ? <p className="mt-1 line-clamp-2 text-sm text-muted">{project.description}</p> : null}
        </div>
        <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
          <div className="flex items-center gap-1">
            <dt className="sr-only">Dauer</dt>
            <Clock className="size-3.5" aria-hidden />
            <dd>{project.duration_s ? formatDuration(project.duration_s) : 'noch keine Quellen'}</dd>
          </div>
          <div className="flex items-center gap-1">
            <dt className="sr-only">Quellen</dt>
            <BookAudio className="size-3.5" aria-hidden />
            <dd>{plural(project.sources, 'Quelle', 'Quellen')}</dd>
          </div>
          <div>
            <dt className="sr-only">Zuletzt geändert</dt>
            <dd>{formatRelative(project.updated_at)}</dd>
          </div>
        </dl>
        {step ? (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted">
              Schritt {step.n} · {step.title}
            </span>
            <StepStatusBadge status={step.status} />
          </div>
        ) : null}
        <div className="mt-auto pt-1">
          <Button
            variant="primary"
            className="w-full"
            iconRight={<ArrowRight className="size-4" aria-hidden />}
            onClick={() => navigate(target)}
            aria-label={`Weiterarbeiten an ${project.title}`}
          >
            Weiterarbeiten
          </Button>
        </div>
      </div>
    </article>
  )
}

const KIND_OPTIONS: { value: ProjectKind; label: string }[] = [
  { value: 'audiobook', label: 'Hörbuch' },
  { value: 'radio_play', label: 'Hörspiel' },
]

function CreateProjectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [visibility, setVisibility] = useState<ProjectVisibility>('private')
  const [kind, setKind] = useState<ProjectKind>('audiobook')
  const [sound, setSound] = useState({ use_sfx: true, use_ambience: true, use_music: false, auto_plan: true })
  const navigate = useNavigate()
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () =>
      projectApi.create(
        title.trim(),
        description.trim(),
        visibility,
        kind,
        kind === 'radio_play' ? { enabled: true, ...sound, auto_search: sound.auto_plan } : undefined,
      ),
    onSuccess: (p) => {
      void qc.invalidateQueries({ queryKey: qk.projects })
      onOpenChange(false)
      setTitle('')
      setDescription('')
      setVisibility('private')
      setKind('audiobook')
      navigate(stepPath(p.id, 1))
    },
  })
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Neues Projekt"
      description="Ein Projekt bündelt die Hörbücher einer Reihe und die daraus entstehende Fortsetzung."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Abbrechen
          </Button>
          <Button variant="primary" type="submit" form="create-project" loading={m.isPending} disabled={!title.trim()}>
            Projekt anlegen
          </Button>
        </>
      }
    >
      <form
        id="create-project"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (title.trim()) m.mutate()
        }}
      >
        <Field label="Titel">
          {({ id }) => (
            <Input id={id} value={title} maxLength={200} autoFocus onChange={(e) => setTitle(e.target.value)} placeholder="z. B. Die Leuchtturm-Reihe" />
          )}
        </Field>
        <Field label="Beschreibung (optional)">
          {({ id }) => <Textarea id={id} value={description} maxLength={4000} onChange={(e) => setDescription(e.target.value)} rows={3} />}
        </Field>
        <div className="space-y-1.5">
          <span className="hw-label">Projekttyp</span>
          <Segmented label="Projekttyp" value={kind} options={KIND_OPTIONS} onChange={setKind} />
          <p className="text-sm text-muted" data-testid="kind-help">
            {kind === 'audiobook'
              ? 'Erzähler und Figurenstimmen wie bisher. Das Soundstudio bleibt aus und kann später eingeschaltet werden.'
              : 'Szenen mit Dialogen, Geräuschen und Atmosphäre. Die Vertonung wird automatisch geplant; Online-Geräuschsuchen nur nach ausdrücklicher Freigabe.'}
          </p>
          {kind === 'radio_play' ? (
            <div className="grid gap-2 rounded-xl border border-line p-3 sm:grid-cols-2" data-testid="radio-options">
              <Checkbox checked={sound.use_sfx} onCheckedChange={(v) => setSound((s) => ({ ...s, use_sfx: v }))} label="Geräusche" />
              <Checkbox checked={sound.use_ambience} onCheckedChange={(v) => setSound((s) => ({ ...s, use_ambience: v }))} label="Atmosphäre" />
              <Checkbox checked={sound.use_music} onCheckedChange={(v) => setSound((s) => ({ ...s, use_music: v }))} label="Musik (optional)" />
              <Checkbox checked={sound.auto_plan} onCheckedChange={(v) => setSound((s) => ({ ...s, auto_plan: v }))} label="Vertonung automatisch planen" />
              <p className="text-xs text-muted sm:col-span-2">Alle Optionen sind später im Soundstudio änderbar.</p>
            </div>
          ) : null}
        </div>
        <div className="space-y-1.5">
          <span className="hw-label">Sichtbarkeit</span>
          <Segmented label="Sichtbarkeit" value={visibility} options={VISIBILITY_OPTIONS} onChange={setVisibility} />
          <p className="text-sm text-muted">
            {visibility === 'private'
              ? 'Nur du siehst dieses Projekt. Du kannst es später für alle freigeben.'
              : 'Alle angemeldeten Benutzer sehen und bearbeiten dieses Projekt. Löschen und Sichtbarkeit ändern nur du und die Administration.'}
          </p>
        </div>
        {m.error ? <ErrorBox error={m.error} compact /> : null}
      </form>
    </Dialog>
  )
}

function RenameDialog({ project, onClose }: { project: Project | null; onClose: () => void }) {
  const [title, setTitle] = useState(project?.title ?? '')
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () => projectApi.patch(project!.id, { title: title.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.projects })
      onClose()
    },
  })
  return (
    <Dialog
      open={!!project}
      onOpenChange={(o) => !o && onClose()}
      title="Projekt umbenennen"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!title.trim()} onClick={() => m.mutate()}>
            Speichern
          </Button>
        </>
      }
    >
      <Field label="Titel">{({ id }) => <Input id={id} value={title} onChange={(e) => setTitle(e.target.value)} />}</Field>
      {m.error ? <ErrorBox error={m.error} compact className="mt-3" /> : null}
    </Dialog>
  )
}

export function ProjectsPage() {
  useLiveEvents(null)
  const qc = useQueryClient()
  const toast = useToast()
  const [createOpen, setCreateOpen] = useState(false)
  const [toDelete, setToDelete] = useState<Project | null>(null)
  const [toRename, setToRename] = useState<Project | null>(null)
  const projects = useQuery({ queryKey: qk.projects, queryFn: projectApi.list })
  return (
    <div className="hw-scroll h-full overflow-y-auto">
      <main className="mx-auto max-w-7xl px-4 py-8 md:px-8">
        <div className="mb-8 flex flex-wrap items-end gap-4">
          <div className="flex-1">
            <p className="hw-eyebrow">Übersicht</p>
            <h1 className="mt-1 font-display text-3xl font-semibold md:text-4xl">Projekte</h1>
            <p className="mt-2 max-w-2xl text-muted">
              Lade Hörbücher hoch, prüfe Transkript und Sprecher, gestalte Stimmen und erzeuge eine neue, mehrstimmige Fortsetzung.
            </p>
          </div>
          <Button variant="primary" size="lg" icon={<Plus className="size-4" aria-hidden />} onClick={() => setCreateOpen(true)}>
            Neues Projekt
          </Button>
        </div>
        {projects.isPending ? <PageSpinner label="Projekte werden geladen …" /> : null}
        {projects.error ? <ErrorBox error={projects.error} onRetry={() => void projects.refetch()} /> : null}
        {projects.data && projects.data.length === 0 ? (
          <EmptyState
            icon={<BookAudio className="size-10" aria-hidden />}
            title="Noch kein Projekt"
            action={
              <Button variant="primary" icon={<Plus className="size-4" aria-hidden />} onClick={() => setCreateOpen(true)}>
                Erstes Projekt anlegen
              </Button>
            }
          >
            Starte mit einem Projekt und lade im ersten Schritt deine ungeschützten Hörbuchdateien hoch.
          </EmptyState>
        ) : null}
        {projects.data && projects.data.length > 0 ? (
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-3">
            {projects.data.map((p) => (
              <ProjectCard key={p.id} project={p} onDelete={setToDelete} onRename={setToRename} />
            ))}
          </div>
        ) : null}
      </main>
      <CreateProjectDialog open={createOpen} onOpenChange={setCreateOpen} />
      {toRename ? <RenameDialog key={toRename.id} project={toRename} onClose={() => setToRename(null)} /> : null}
      <ConfirmDialog
        open={!!toDelete}
        onOpenChange={(o) => !o && setToDelete(null)}
        title={`„${toDelete?.title ?? ''}“ endgültig löschen?`}
        confirmLabel="Endgültig löschen"
        danger
        testId="delete-project-dialog"
        onConfirm={async () => {
          if (!toDelete) return
          const res = await projectApi.remove(toDelete.id)
          await qc.invalidateQueries({ queryKey: qk.projects })
          qc.removeQueries({ queryKey: ['p', toDelete.id] })
          toast.success('Projekt gelöscht', `${formatBytes(res.bytes_freed)} Speicher freigegeben.`)
        }}
      >
        <p>Das Löschen kann nicht rückgängig gemacht werden. Entfernt werden:</p>
        <ul className="list-disc space-y-1 pl-5">
          <li>die hochgeladenen Originaldateien und ihre Analysefassungen,</li>
          <li>Transkripte, Sprecher, Hörproben und Rollen,</li>
          <li>alle abgeleiteten Stimmdateien (Referenzaudio, Stimmprofile, Test- und Satzsynthesen),</li>
          <li>Skripte sowie alle Produktionen und Exporte (M4B, MP3, WAV).</li>
        </ul>
        <p>Laufende Aufträge dieses Projekts werden abgebrochen.</p>
      </ConfirmDialog>
    </div>
  )
}
