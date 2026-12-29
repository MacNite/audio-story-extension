import { useMutation, useQueryClient } from '@tanstack/react-query'
import { BookOpen, MessagesSquare, Pencil, Plus, RefreshCw, Trash2, UserPlus } from 'lucide-react'
import { useMemo, useState } from 'react'
import { castingApi, scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Bible, BibleContent, Job } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { AiTargetLine } from '../../../components/textai/AiStart'
import { useAiStart } from '../../../components/textai/useAiStart'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Input, Textarea } from '../../../components/ui/Field'
import { isActive } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { formatDateTime, sentences } from '../../../lib/format'
import { STATUS_TONE } from '../voices/castingLogic'
import { useCastingHint } from '../voices/useCastingHint'
import { ExternalChatDialog } from './ExternalChatDialog'
import { RoleLimitNote } from './RoleLimit'
import { useRolePolicy } from './useRolePolicy'

const EMPTY: BibleContent = {
  premise: '',
  setting: '',
  tone: '',
  characters: [],
  relationships: [],
  events: [],
  open_threads: [],
}

function ListEditor<T>({
  label,
  items,
  onChange,
  make,
  render,
}: {
  label: string
  items: T[]
  onChange: (items: T[]) => void
  make: () => T
  render: (item: T, set: (v: T) => void) => React.ReactNode
}) {
  return (
    <fieldset className="space-y-2">
      <legend className="hw-label">{label}</legend>
      {items.map((it, i) => (
        <div key={i} className="flex items-start gap-2">
          <div className="min-w-0 flex-1">{render(it, (v) => onChange(items.map((x, j) => (j === i ? v : x))))}</div>
          <IconButton size="sm" label={`${label}: Eintrag ${i + 1} entfernen`} onClick={() => onChange(items.filter((_, j) => j !== i))}>
            <Trash2 className="size-4" aria-hidden />
          </IconButton>
        </div>
      ))}
      <Button size="sm" variant="ghost" icon={<Plus className="size-3.5" aria-hidden />} onClick={() => onChange([...items, make()])}>
        Eintrag hinzufügen
      </Button>
    </fieldset>
  )
}

function BibleEditor({ projectId, initial, onClose }: { projectId: string; initial: BibleContent; onClose: () => void }) {
  const qc = useQueryClient()
  const save = useSave()
  const [c, setC] = useState<BibleContent>({ ...EMPTY, ...initial })
  const [busy, setBusy] = useState(false)
  const set = <K extends keyof BibleContent>(k: K, v: BibleContent[K]) => setC((prev) => ({ ...prev, [k]: v }))
  const submit = async () => {
    setBusy(true)
    const ok = await save.run('bible', async () => {
      await scriptApi.saveBible(projectId, c)
      await qc.invalidateQueries({ queryKey: qk.bible(projectId) })
      return true
    })
    setBusy(false)
    if (ok) onClose()
  }
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
      aria-label="Serienbibel bearbeiten"
    >
      <label className="block">
        <span className="hw-label">Prämisse</span>
        <Textarea value={c.premise} onChange={(e) => set('premise', e.target.value)} rows={3} />
      </label>
      <div className="grid gap-4 md:grid-cols-2">
        <label className="block">
          <span className="hw-label">Schauplatz</span>
          <Textarea value={c.setting} onChange={(e) => set('setting', e.target.value)} rows={3} />
        </label>
        <label className="block">
          <span className="hw-label">Ton</span>
          <Textarea value={c.tone} onChange={(e) => set('tone', e.target.value)} rows={3} />
        </label>
      </div>
      <ListEditor
        label="Figuren"
        items={c.characters}
        onChange={(v) => set('characters', v)}
        make={() => ({ name: '', description: '' })}
        render={(it, upd) => (
          <div className="grid gap-2 sm:grid-cols-[12rem_1fr]">
            <Input value={it.name} onChange={(e) => upd({ ...it, name: e.target.value })} aria-label="Name der Figur" placeholder="Name" />
            <Input value={it.description} onChange={(e) => upd({ ...it, description: e.target.value })} aria-label="Beschreibung der Figur" placeholder="Beschreibung" />
          </div>
        )}
      />
      <ListEditor
        label="Beziehungen"
        items={c.relationships}
        onChange={(v) => set('relationships', v)}
        make={() => ({ a: '', b: '', relation: '' })}
        render={(it, upd) => (
          <div className="grid gap-2 sm:grid-cols-3">
            <Input value={it.a} onChange={(e) => upd({ ...it, a: e.target.value })} aria-label="Figur A" placeholder="Figur A" />
            <Input value={it.relation} onChange={(e) => upd({ ...it, relation: e.target.value })} aria-label="Beziehung" placeholder="Beziehung" />
            <Input value={it.b} onChange={(e) => upd({ ...it, b: e.target.value })} aria-label="Figur B" placeholder="Figur B" />
          </div>
        )}
      />
      {(['events', 'open_threads'] as const).map((k) => (
        <ListEditor
          key={k}
          label={k === 'events' ? 'Ereignisse' : 'Offene Fäden'}
          items={c[k]}
          onChange={(v) => set(k, v)}
          make={() => ({ description: '', source_ref: '' })}
          render={(it, upd) => (
            <div className="grid gap-2 sm:grid-cols-[1fr_12rem]">
              <Input value={it.description} onChange={(e) => upd({ ...it, description: e.target.value })} aria-label="Beschreibung" placeholder="Beschreibung" />
              <Input value={it.source_ref} onChange={(e) => upd({ ...it, source_ref: e.target.value })} aria-label="Fundstelle" placeholder="Fundstelle" />
            </div>
          )}
        />
      ))}
      <div className="flex justify-end gap-2 border-t border-line pt-3">
        <Button variant="ghost" onClick={onClose}>
          Abbrechen
        </Button>
        <Button type="submit" variant="primary" loading={busy}>
          Serienbibel speichern
        </Button>
      </div>
    </form>
  )
}

export function BibleView({ projectId, bible, job }: { projectId: string; bible: Bible | undefined; job: Job | null }) {
  const [editing, setEditing] = useState(false)
  const [forceAsk, setForceAsk] = useState(false)
  const [external, setExternal] = useState(false)
  const [genError, setGenError] = useState<unknown>(null)
  const ai = useAiStart()
  const generate = (force: boolean) => {
    setGenError(null)
    // Parameter exakt wie beim Start, damit die Freigabe zum geprüften Plan passt
    return ai.start({
      projectId,
      kind: 'bible',
      params: force ? { force: true } : {},
      start: (planId) => scriptApi.generateBible(projectId, force, planId),
      onError: setGenError,
    })
  }
  const running = isActive(job)
  const c = bible?.content
  const start = () => (bible?.edited ? setForceAsk(true) : void generate(false))
  // Rückkopplung zur Besetzung: welche Figur hat schon eine Rolle und eine Stimme?
  const qc = useQueryClient()
  const casting = useCastingHint(projectId)
  const byFigure = useMemo(
    () => new Map((casting.overview?.persons ?? []).filter((p) => p.bible_name).map((p) => [p.bible_name as string, p])),
    [casting.overview],
  )
  // Eingeschränkt legt die App aus der Bibel keine Rollen an (der Server lehnt es ebenfalls ab)
  const strict = !!useRolePolicy(projectId)?.existing_roles_only
  const missing = (c?.characters ?? []).filter((ch) => {
    const p = byFigure.get(ch.name)
    return p && !p.role_id && !p.ignored
  })
  const adopt = useMutation({
    mutationFn: (names: string[]) => castingApi.rolesFromBible(projectId, names),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['p', projectId] }),
  })

  return (
    <section className="space-y-4" aria-labelledby="bible-title" data-testid="bible-view">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="bible-title" className="flex flex-1 items-center gap-2 font-display text-xl font-semibold">
          <BookOpen className="size-5 text-accent-text" aria-hidden /> Serienbibel
        </h2>
        {bible?.version ? <Badge>Version {bible.version}</Badge> : null}
        {bible?.edited ? <Badge tone="info">Manuell bearbeitet</Badge> : null}
        {bible?.provenance?.external_chat ? <Badge tone="neutral">Externer Chat</Badge> : null}
        {bible?.stale ? <Badge tone="warning">Veraltet</Badge> : null}
        {c && !editing ? (
          <Button size="sm" icon={<Pencil className="size-3.5" aria-hidden />} onClick={() => setEditing(true)}>
            Bearbeiten
          </Button>
        ) : null}
        {c && !editing ? (
          <Button
            size="sm"
            variant="ghost"
            icon={<MessagesSquare className="size-3.5" aria-hidden />}
            onClick={() => setExternal(true)}
            title="Serienbibel in einem externen Chat überarbeiten lassen (ohne API)"
            data-testid="bible-external-chat"
          >
            Externer Chat
          </Button>
        ) : null}
        <Button
          size="sm"
          variant={c ? 'secondary' : 'primary'}
          icon={<RefreshCw className="size-3.5" aria-hidden />}
          loading={ai.isPending || running}
          onClick={start}
          data-testid="bible-generate"
        >
          {c ? 'Neu erzeugen' : 'Serienbibel erzeugen'}
        </Button>
      </div>
      <p className="text-sm text-muted">
        Die Serienbibel fasst Figuren, Beziehungen, Ereignisse und offene Fäden aus den freigegebenen Transkripten zusammen. Sie ist die Grundlage
        für Handlungsplan und Szenen. Zwei Teilaufgaben: Kapitel analysieren und Serienbibel zusammenführen – jede mit eigenem Ziel.
      </p>
      <RoleLimitNote projectId={projectId} />
      <AiTargetLine projectId={projectId} kind="bible" />
      {bible?.stale ? (
        <Notice tone="warning" title="Die Serienbibel ist veraltet" testId="bible-stale">
          {bible.stale_reasons?.length ? sentences(bible.stale_reasons) : 'Die Transkripte haben sich seit der Erstellung geändert.'} Erzeuge sie neu, damit der
          aktuelle Stand berücksichtigt wird. Die vorhandene Bibel bleibt bis dahin erhalten.
        </Notice>
      ) : null}
      {bible?.role_problem ? (
        <Notice tone="warning" title="Die Serienbibel passt nicht zur Rollenvorgabe" testId="bible-role-problem">
          {bible.role_problem}
        </Notice>
      ) : null}
      {job && (running || job.status === 'failed') ? <InlineJob job={job} /> : null}
      {genError ? <ErrorBox error={genError} onRetry={start} /> : null}
      {ai.dialog}
      {external ? <ExternalChatDialog open={external} onOpenChange={setExternal} projectId={projectId} initialTask="bible" /> : null}

      {editing ? (
        <BibleEditor projectId={projectId} initial={c ?? EMPTY} onClose={() => setEditing(false)} />
      ) : c ? (
        <div className="space-y-5">
          <div className="grid gap-4 md:grid-cols-3">
            {(
              [
                ['Prämisse', c.premise],
                ['Schauplatz', c.setting],
                ['Ton', c.tone],
              ] as const
            ).map(([k, v]) => (
              <div key={k} className="rounded-xl border border-line bg-surface-1 p-4">
                <p className="hw-eyebrow mb-1">{k}</p>
                <p className="text-sm whitespace-pre-line">{v || '–'}</p>
              </div>
            ))}
          </div>
          {c.characters.length ? (
            <div>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <h3 className="hw-eyebrow flex-1">Figuren</h3>
                {missing.length > 1 && !strict ? (
                  <Button
                    size="sm"
                    icon={<UserPlus className="size-3.5" aria-hidden />}
                    loading={adopt.isPending && (adopt.variables?.length ?? 0) > 1}
                    disabled={adopt.isPending}
                    onClick={() => adopt.mutate(missing.map((ch) => ch.name))}
                    data-testid="bible-adopt-all"
                  >
                    Alle ohne Rolle übernehmen ({missing.length})
                  </Button>
                ) : null}
              </div>
              {adopt.error ? <ErrorBox error={adopt.error} compact className="mb-2" /> : null}
              <ul className="grid gap-2 md:grid-cols-2">
                {c.characters.map((ch, i) => {
                  const p = byFigure.get(ch.name)
                  return (
                    <li key={i} className="space-y-1.5 rounded-xl border border-line bg-surface-1 p-3 text-sm" data-testid="bible-character" data-name={ch.name}>
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="flex-1 font-semibold">{ch.name}</p>
                        {p && casting.overview ? (
                          <Badge tone={p.ignored ? 'neutral' : STATUS_TONE[p.status]}>
                            {p.ignored ? 'ausgeblendet' : p.role_id && p.name !== ch.name ? `${casting.overview.status_labels[p.status]} (${p.name})` : casting.overview.status_labels[p.status]}
                          </Badge>
                        ) : null}
                      </div>
                      <p className="text-muted">{ch.description}</p>
                      {p && !p.role_id && !p.ignored && !strict ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={<UserPlus className="size-3.5" aria-hidden />}
                          loading={adopt.isPending && adopt.variables?.length === 1 && adopt.variables[0] === ch.name}
                          disabled={adopt.isPending}
                          onClick={() => adopt.mutate([ch.name])}
                          aria-label={`${ch.name} als Rolle übernehmen`}
                        >
                          Als Rolle übernehmen
                        </Button>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            </div>
          ) : null}
          {c.relationships.length ? (
            <div>
              <h3 className="hw-eyebrow mb-2">Beziehungen</h3>
              <ul className="space-y-1 text-sm">
                {c.relationships.map((r, i) => (
                  <li key={i}>
                    <span className="font-medium">{r.a}</span> – {r.relation} – <span className="font-medium">{r.b}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {(['events', 'open_threads'] as const).map((k) =>
            c[k].length ? (
              <div key={k}>
                <h3 className="hw-eyebrow mb-2">{k === 'events' ? 'Ereignisse' : 'Offene Fäden'}</h3>
                <ul className="list-disc space-y-1 pl-5 text-sm">
                  {c[k].map((e, i) => (
                    <li key={i}>
                      {e.description} {e.source_ref ? <span className="text-xs text-subtle">({e.source_ref})</span> : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null,
          )}
          {bible?.updated_at ? <p className="text-xs text-subtle">Stand: {formatDateTime(bible.updated_at)}</p> : null}
        </div>
      ) : !running ? (
        <EmptyState icon={<BookOpen className="size-8" aria-hidden />} title="Noch keine Serienbibel">
          Gib zuerst in Schritt 2 die Transkripte der Textquellen frei. Du kannst die Serienbibel auch selbst schreiben.
          <div className="mt-3">
            <Button size="sm" onClick={() => setEditing(true)}>
              Selbst schreiben
            </Button>
          </div>
        </EmptyState>
      ) : null}

      <ConfirmDialog
        open={forceAsk}
        onOpenChange={setForceAsk}
        title="Manuell bearbeitete Serienbibel überschreiben?"
        confirmLabel="Überschreiben und neu erzeugen"
        danger
        onConfirm={() => generate(true)}
      >
        <p>Du hast die Serienbibel selbst bearbeitet. Eine neue Erzeugung ersetzt deine Änderungen vollständig.</p>
      </ConfirmDialog>
    </section>
  )
}
