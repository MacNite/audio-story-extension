import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core'
import { missingCasting, SCRIPT_STATUS_LABEL } from './scriptLogic'
import { SortableContext, arrayMove, sortableKeyboardCoordinates, verticalListSortingStrategy } from '@dnd-kit/sortable'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Clock, FileText, ListTree, MessagesSquare, Pencil, Plus, Sparkles, Trash2, Wand2 } from 'lucide-react'
import { Fragment, useMemo, useState } from 'react'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import { resourceApi, resourceKeys } from '../../../api/resources'
import type { Asset, Job, Role, RolePolicySummary, ScriptBlock, ScriptChapter, ScriptVersionDetail, Voice } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { AiTargetLine } from '../../../components/textai/AiStart'
import { useAiStart } from '../../../components/textai/useAiStart'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Field, Input, Textarea } from '../../../components/ui/Field'
import { isActive } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { useSynced } from '../../../hooks/useSynced'
import { cn } from '../../../lib/cn'
import { formatDuration, formatNumber, sentences } from '../../../lib/format'
import { CueMarkers } from '../resources/CueMarkers'
import { PlacementDialog } from '../resources/PlacementDialog'
import { addCues, chapterMarkers } from '../resources/cueLogic'
import { useCueLayer, useCueOverview } from '../resources/useCues'
import { BlockCard } from './BlockCard'
import { ExternalChatDialog } from './ExternalChatDialog'
import { RoleLimitNote, VersionRolesEditor } from './RoleLimit'


function StatsBar({ version, roles }: { version: ScriptVersionDetail; roles: Role[] }) {
  const st = version.stats
  const missing = missingCasting(version, new Map(roles.map((r) => [r.id, r.name])))
  return (
    <div className="space-y-2" data-testid="script-stats">
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <div className="flex items-center gap-1.5">
          <dt className="text-muted">Wörter</dt>
          <dd className="font-semibold tabular-nums">{formatNumber(st.words)}</dd>
        </div>
        <div className="flex items-center gap-1.5">
          <Clock className="size-3.5 text-subtle" aria-hidden />
          <dt className="text-muted">Laufzeit ca.</dt>
          <dd className="font-semibold">{formatDuration(st.seconds)}</dd>
          <dd className="text-xs text-subtle">({st.estimate_basis === 'gemessen' ? 'gemessen' : `Schätzung: ${st.estimate_basis}`})</dd>
        </div>
        <div className="flex items-center gap-1.5">
          <dt className="text-muted">Blöcke</dt>
          <dd className="font-semibold tabular-nums">{version.blocks.length}</dd>
        </div>
      </dl>
      {missing.length ? (
        <Notice tone="warning" icon={<AlertTriangle className="size-4" aria-hidden />} title="Fehlende Besetzung">
          <span data-testid="missing-casting">{missing.map((m) => `${m.name} (${m.blocks} ${m.blocks === 1 ? 'Block' : 'Blöcke'})`).join(', ')}</span> – weise in Schritt 4
          jeder Rolle eine bestätigte Stimme zu.
        </Notice>
      ) : null}
    </div>
  )
}

function OutlineView({ version, editable, projectId }: { version: ScriptVersionDetail; editable: boolean; projectId: string }) {
  const qc = useQueryClient()
  const save = useSave()
  const chapters = version.outline.chapters ?? []
  const [open, setOpen] = useState(false)
  const updateScene = (ci: number, si: number, summary: string) =>
    void save.run(`outline:${ci}:${si}`, async () => {
      const outline = {
        ...version.outline,
        chapters: chapters.map((c, i) => (i !== ci ? c : { ...c, scenes: c.scenes.map((s, j) => (j !== si ? s : { ...s, summary })) })),
      }
      await scriptApi.saveOutline(version.id, outline)
      await qc.invalidateQueries({ queryKey: qk.scriptVersion(projectId, version.id) })
    })
  if (!chapters.length) return null
  return (
    <details className="rounded-xl border border-line bg-surface-1" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary className="flex cursor-pointer items-center gap-2 px-4 py-3 text-sm font-semibold">
        <ListTree className="size-4 text-accent-text" aria-hidden /> Handlungsplan
        {version.outline.logline ? <span className="truncate font-normal text-muted">– {version.outline.logline}</span> : null}
      </summary>
      <ol className="space-y-3 border-t border-line px-4 py-3">
        {chapters.map((c, ci) => (
          <li key={ci}>
            <p className="font-semibold">
              {ci + 1}. {c.title}
            </p>
            <p className="text-sm text-muted">{c.summary}</p>
            <ol className="mt-2 space-y-2 border-l-2 border-line pl-3">
              {c.scenes.map((s, si) => (
                <li key={s.id} className="text-sm">
                  <span className="text-xs text-subtle">
                    Szene {si + 1} · ca. {s.target_words} Wörter{s.roles.length ? ` · ${s.roles.join(', ')}` : ''}
                  </span>
                  {editable ? (
                    <OutlineSceneText value={s.summary} onSave={(v) => updateScene(ci, si, v)} />
                  ) : (
                    <p>{s.summary}</p>
                  )}
                </li>
              ))}
            </ol>
          </li>
        ))}
      </ol>
    </details>
  )
}

function OutlineSceneText({ value, onSave }: { value: string; onSave: (v: string) => void }) {
  const [text, setText] = useSynced(value)
  return (
    <Textarea
      value={text}
      rows={2}
      className="mt-1 min-h-[2.5rem] text-sm"
      aria-label="Inhalt der Szene"
      onChange={(e) => setText(e.target.value)}
      onBlur={() => text.trim() && text !== value && onSave(text)}
    />
  )
}

function ChapterHeader({ chapter, editable, projectId, versionId, blocks }: { chapter: ScriptChapter; editable: boolean; projectId: string; versionId: string; blocks: number }) {
  const qc = useQueryClient()
  const save = useSave()
  const [edit, setEdit] = useState(false)
  const [title, setTitle] = useSynced(chapter.title)
  const [summary, setSummary] = useSynced(chapter.summary)
  const [del, setDel] = useState(false)
  const commit = () =>
    void save.run(`chapter:${chapter.id}`, async () => {
      await scriptApi.patchChapter(chapter.id, title.trim() || chapter.title, summary)
      await qc.invalidateQueries({ queryKey: qk.scriptVersion(projectId, versionId) })
      setEdit(false)
    })
  if (edit) {
    return (
      <div className="space-y-2 rounded-xl border border-line bg-surface-1 p-3">
        <Field label="Kapiteltitel">{({ id }) => <Input id={id} value={title} onChange={(e) => setTitle(e.target.value)} />}</Field>
        <Field label="Zusammenfassung">{({ id }) => <Textarea id={id} value={summary} onChange={(e) => setSummary(e.target.value)} rows={2} />}</Field>
        <div className="flex justify-end gap-2">
          <Button size="sm" variant="ghost" onClick={() => setEdit(false)}>
            Abbrechen
          </Button>
          <Button size="sm" variant="primary" onClick={commit}>
            Speichern
          </Button>
        </div>
      </div>
    )
  }
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <h3 className="font-display text-xl font-semibold" data-testid="chapter-title">
          {chapter.idx + 1}. {chapter.title}
        </h3>
        {chapter.summary ? <p className="text-sm text-muted">{chapter.summary}</p> : null}
      </div>
      {editable ? (
        <>
          <IconButton size="sm" label="Kapitel bearbeiten" onClick={() => setEdit(true)}>
            <Pencil className="size-4" aria-hidden />
          </IconButton>
          <IconButton size="sm" label="Kapitel löschen" onClick={() => setDel(true)}>
            <Trash2 className="size-4" aria-hidden />
          </IconButton>
        </>
      ) : null}
      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title={`Kapitel „${chapter.title}“ löschen?`}
        confirmLabel="Kapitel löschen"
        danger
        onConfirm={async () => {
          await scriptApi.deleteChapter(chapter.id)
          await qc.invalidateQueries({ queryKey: qk.scriptVersion(projectId, versionId) })
        }}
      >
        <p>Das Kapitel und seine {blocks} Blöcke werden aus diesem Entwurf entfernt.</p>
      </ConfirmDialog>
    </div>
  )
}

function RewriteDialog({
  open,
  onOpenChange,
  onSubmit,
  busy,
  manualCount,
  projectId,
  version,
  sceneId,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  onSubmit: (instruction: string) => void
  busy: boolean
  manualCount: number
  projectId: string
  version: ScriptVersionDetail
  sceneId: string
}) {
  const [text, setText] = useState('')
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Szene neu schreiben"
      description="Die Text-KI schreibt die Szene mit deiner Anweisung neu. Externe Ziele erhalten Daten erst nach Vorschau und Freigabe."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Abbrechen
          </Button>
          <Button
            variant="primary"
            loading={busy}
            onClick={() => {
              onSubmit(text.trim())
              onOpenChange(false)
            }}
          >
            Neu schreiben
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label="Anweisung" help="Z. B. „spannender, mehr Dialog zwischen Lena und dem Kapitän, kürzer“.">
          {({ id, describedBy }) => <Textarea id={id} aria-describedby={describedBy} value={text} onChange={(e) => setText(e.target.value)} rows={3} />}
        </Field>
        <RoleLimitNote projectId={projectId} version={version} />
        {manualCount ? (
          <Notice tone="info">
            {manualCount} manuell bearbeitete{manualCount === 1 ? 'r Block bleibt' : ' Blöcke bleiben'} erhalten.
          </Notice>
        ) : null}
        {open ? <AiTargetLine projectId={projectId} kind="rewrite_scene" params={{ version_id: version.id, scene_id: sceneId, instruction: '' }} /> : null}
      </div>
    </Dialog>
  )
}

function SceneGroup({
  sceneId,
  index,
  blocks,
  projectId,
  version,
  editable,
  rewriteJob,
  children,
}: {
  sceneId: string
  index: number
  blocks: ScriptBlock[]
  projectId: string
  version: ScriptVersionDetail
  editable: boolean
  rewriteJob: Job | null
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(false)
  const [external, setExternal] = useState(false)
  const [rewriteError, setRewriteError] = useState<unknown>(null)
  const ai = useAiStart()
  const rewrite = (instruction: string) => {
    setRewriteError(null)
    void ai.start({
      projectId,
      kind: 'rewrite_scene',
      params: { version_id: version.id, scene_id: sceneId, instruction },
      start: (planId) => scriptApi.rewriteScene(version.id, sceneId, instruction, planId),
      onError: setRewriteError,
    })
  }
  const running = isActive(rewriteJob)
  const summary = (version.outline.chapters ?? []).flatMap((c) => c.scenes).find((s) => s.id === sceneId)?.summary
  return (
    <section className="space-y-2" aria-label={`Szene ${index + 1}`}>
      {sceneId ? (
        <div className="flex flex-wrap items-center gap-2 pt-2">
          <span className="hw-eyebrow">Szene {index + 1}</span>
          {summary ? <span className="min-w-0 flex-1 truncate text-xs text-muted">{summary}</span> : <span className="flex-1" />}
          {editable ? (
            <Button size="sm" variant="ghost" icon={<Wand2 className="size-3.5" aria-hidden />} loading={ai.isPending || running} onClick={() => setOpen(true)} data-testid="rewrite-scene">
              Szene neu schreiben
            </Button>
          ) : null}
          {editable && summary ? (
            <Button
              size="sm"
              variant="ghost"
              icon={<MessagesSquare className="size-3.5" aria-hidden />}
              onClick={() => setExternal(true)}
              title="Szene in einem externen Chat neu schreiben lassen (ohne API)"
              data-testid="scene-external-chat"
            >
              Externer Chat
            </Button>
          ) : null}
        </div>
      ) : null}
      {rewriteJob && (running || rewriteJob.status === 'failed') ? <InlineJob job={rewriteJob} /> : null}
      {rewriteError ? <ErrorBox error={rewriteError} compact /> : null}
      {children}
      <RewriteDialog
        open={open}
        onOpenChange={setOpen}
        busy={ai.isPending}
        manualCount={blocks.filter((b) => b.manual).length}
        onSubmit={rewrite}
        projectId={projectId}
        version={version}
        sceneId={sceneId}
      />
      {external ? (
        <ExternalChatDialog open={external} onOpenChange={setExternal} projectId={projectId} version={version} initialTask="scene" sceneId={sceneId} />
      ) : null}
      {ai.dialog}
    </section>
  )
}

export function ChapterEditor({
  projectId,
  version,
  chapter,
  roles,
  voices,
  assets,
  editable,
  jobs,
}: {
  projectId: string
  version: ScriptVersionDetail
  chapter: ScriptChapter
  roles: Role[]
  voices: Voice[]
  assets: Asset[]
  editable: boolean
  jobs: Job[]
}) {
  const qc = useQueryClient()
  const save = useSave()
  const vkey = qk.scriptVersion(projectId, version.id)
  const blocks = useMemo(
    () => version.blocks.filter((b) => b.chapter_id === chapter.id).sort((a, b) => a.position - b.position),
    [version.blocks, chapter.id],
  )
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )
  const groups = useMemo(() => {
    const out: { sceneId: string; blocks: ScriptBlock[] }[] = []
    for (const b of blocks) {
      const last = out[out.length - 1]
      if (last && last.sceneId === b.scene_id) last.blocks.push(b)
      else out.push({ sceneId: b.scene_id, blocks: [b] })
    }
    return out
  }, [blocks])
  const addBlock = useMutation({
    mutationFn: () =>
      scriptApi.addBlock(version.id, {
        chapter_id: chapter.id,
        after_block_id: blocks[blocks.length - 1]?.id ?? null,
        role_id: roles.find((r) => r.kind === 'narrator')?.id ?? roles[0]?.id ?? null,
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: vkey }),
  })
  const onDragEnd = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return
    const ids = blocks.map((b) => b.id)
    const from = ids.indexOf(String(e.active.id))
    const to = ids.indexOf(String(e.over.id))
    if (from < 0 || to < 0) return
    const ordered = arrayMove(blocks, from, to)
    qc.setQueryData<ScriptVersionDetail>(vkey, (prev) =>
      prev
        ? {
            ...prev,
            blocks: prev.blocks.map((b) => {
              const i = ordered.findIndex((x) => x.id === b.id)
              return i >= 0 ? { ...b, position: (i + 1) * 10 } : b
            }),
          }
        : prev,
    )
    void save.run(`move:${String(e.active.id)}`, async () => {
      try {
        await scriptApi.moveBlock(version.id, String(e.active.id), chapter.id, to)
      } finally {
        void qc.invalidateQueries({ queryKey: vkey })
      }
    })
  }
  const per = version.stats.per_chapter[chapter.id]
  // Audioressourcen: nicht gesprochene Einspielungen, zwischen den Blöcken sichtbar
  const library = useQuery({ queryKey: resourceKeys.list(projectId), queryFn: () => resourceApi.list(projectId) })
  const hasResources = !!library.data?.resources.length
  const cues = useCueOverview(projectId, hasResources ? version.id : null)
  const { change } = useCueLayer(projectId, version.id, 'script')
  const [insertAt, setInsertAt] = useState<{ scope: 'block_before' | 'block_after'; sid: string } | null>(null)
  const markers = useMemo(() => (cues.data ? chapterMarkers(cues.data, chapter.stable_id) : null), [cues.data, chapter.stable_id])

  return (
    <div className="space-y-3" data-testid="chapter-editor">
      <ChapterHeader chapter={chapter} editable={editable} projectId={projectId} versionId={version.id} blocks={blocks.length} />
      {per ? (
        <p className="text-xs text-subtle">
          {per.blocks} Blöcke · {formatNumber(per.words)} Wörter · ca. {formatDuration(per.seconds)}
        </p>
      ) : null}
      {!blocks.length ? (
        <EmptyState icon={<FileText className="size-7" aria-hidden />} title="Noch kein Text in diesem Kapitel">
          {editable ? 'Lass Szenen schreiben oder füge selbst Blöcke hinzu.' : 'Dieses Kapitel ist leer.'}
        </EmptyState>
      ) : null}
      <CueMarkers entries={markers?.start} />
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
        <SortableContext items={blocks.map((b) => b.id)} strategy={verticalListSortingStrategy}>
          {groups.map((g, gi) => (
            <SceneGroup
              key={`${g.sceneId}-${gi}`}
              sceneId={g.sceneId}
              index={gi}
              blocks={g.blocks}
              projectId={projectId}
              version={version}
              editable={editable}
              rewriteJob={jobs.find((j) => j.kind === 'rewrite_scene' && j.params.scene_id === g.sceneId && j.params.version_id === version.id) ?? null}
            >
              <ol className="space-y-2">
                {g.blocks.map((b) => (
                  <Fragment key={b.id}>
                    <CueMarkers entries={markers?.before.get(b.stable_id)} as="li" />
                    <BlockCard
                      projectId={projectId}
                      version={version}
                      block={b}
                      roles={roles}
                      voices={voices}
                      assets={assets}
                      chapters={version.chapters}
                      editable={editable}
                      dragDisabled={false}
                      onInsertAudio={editable && cues.data ? (scope, sid) => setInsertAt({ scope, sid }) : undefined}
                    />
                    <CueMarkers entries={markers?.after.get(b.stable_id)} as="li" />
                  </Fragment>
                ))}
              </ol>
            </SceneGroup>
          ))}
        </SortableContext>
      </DndContext>
      <CueMarkers entries={markers?.end} />
      {insertAt && cues.data && library.data ? (
        <PlacementDialog
          open
          onOpenChange={(o) => !o && setInsertAt(null)}
          data={cues.data}
          resources={library.data.resources}
          initial={{ scope: insertAt.scope, targets: [insertAt.sid] }}
          onSubmit={(d) => void change((l) => addCues(l, d.resourceId, d.scope, d.targets))}
        />
      ) : null}
      {editable ? (
        <Button size="sm" variant="secondary" icon={<Plus className="size-3.5" aria-hidden />} loading={addBlock.isPending} onClick={() => addBlock.mutate()}>
          Block am Kapitelende hinzufügen
        </Button>
      ) : null}
      {addBlock.error ? <ErrorBox error={addBlock.error} compact /> : null}
    </div>
  )
}

/** Werkzeugleiste einer Fassung: Titel, Status, Handlungsplan/Szenen erzeugen. */
/** Erstes Kapitel des Plans mit noch ungeschriebenen Szenen (sonst das erste). */
function firstOpenChapter(version: ScriptVersionDetail): number {
  const written = new Set(version.blocks.map((b) => b.scene_id).filter(Boolean))
  const i = (version.outline.chapters ?? []).findIndex((c) => c.scenes.some((s) => !written.has(s.id)))
  return Math.max(0, i)
}

export function VersionHeader({
  projectId,
  version,
  roles = [],
  policy,
  outlineJob,
  scenesJob,
  onFork,
  forking,
}: {
  projectId: string
  version: ScriptVersionDetail
  roles?: Role[]
  policy?: RolePolicySummary
  outlineJob: Job | null
  scenesJob: Job | null
  onFork: () => void
  forking: boolean
}) {
  const qc = useQueryClient()
  const save = useSave()
  const editable = version.status === 'draft'
  const [title, setTitle] = useSynced(version.title)
  const [del, setDel] = useState(false)
  const [regenAsk, setRegenAsk] = useState(false)
  const [external, setExternal] = useState(false)
  const [aiError, setAiError] = useState<unknown>(null)
  const aiOutline = useAiStart()
  const aiScenes = useAiStart()
  const startOutline = () => {
    setAiError(null)
    return aiOutline.start({
      projectId,
      kind: 'outline',
      params: { version_id: version.id },
      start: (planId) => scriptApi.outline(version.id, planId),
      onError: setAiError,
    })
  }
  const startScenes = () => {
    setAiError(null)
    return aiScenes.start({
      projectId,
      kind: 'scenes',
      params: { version_id: version.id },
      start: (planId) => scriptApi.scenes(version.id, planId),
      onError: setAiError,
    })
  }
  const addChapter = useMutation({
    mutationFn: () => scriptApi.addChapter(version.id, `Kapitel ${version.chapters.length + 1}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.scriptVersion(projectId, version.id) }),
  })
  const hasOutline = !!version.outline.chapters?.length
  const outlineRunning = isActive(outlineJob)
  const scenesRunning = isActive(scenesJob)
  const totalScenes = (version.outline.chapters ?? []).reduce((n, c) => n + c.scenes.length, 0)
  // Nur Szenen des aktuellen Handlungsplans zählen (alte Szenen-IDs aus früheren Plänen nicht)
  const planScenes = new Set((version.outline.chapters ?? []).flatMap((c) => c.scenes.map((sc) => sc.id)))
  const writtenScenes = new Set(version.blocks.map((b) => b.scene_id).filter((id) => id && planScenes.has(id))).size

  return (
    <div className="space-y-3 rounded-2xl border border-line bg-surface-1 p-4">
      <div className="flex flex-wrap items-center gap-2">
        {editable ? (
          <Input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() =>
              title.trim() &&
              title !== version.title &&
              void save.run(`version-title:${version.id}`, async () => {
                await scriptApi.patch(version.id, { title: title.trim() })
                await qc.invalidateQueries({ queryKey: ['p', projectId, 'script'] })
              })
            }
            aria-label="Titel der Fassung"
            className="h-10 max-w-md flex-1 font-display text-lg font-semibold"
          />
        ) : (
          <h2 className="font-display text-xl font-semibold">{version.title}</h2>
        )}
        <Badge>Version {version.number}</Badge>
        <Badge tone={version.status === 'approved' ? 'success' : version.status === 'draft' ? 'warning' : 'neutral'}>
          {SCRIPT_STATUS_LABEL[version.status]}
        </Badge>
        <div className="flex-1" />
        {editable ? (
          <IconButton size="sm" label="Entwurf löschen" onClick={() => setDel(true)}>
            <Trash2 className="size-4" aria-hidden />
          </IconButton>
        ) : (
          <Button size="sm" icon={<Pencil className="size-3.5" aria-hidden />} loading={forking} onClick={onFork}>
            Neue Version bearbeiten
          </Button>
        )}
      </div>
      <StatsBar version={version} roles={roles} />
      {version.stale_reasons?.length ? (
        <Notice tone="warning" title={editable ? 'Dieser Entwurf ist veraltet' : 'Seit dieser Fassung hat sich etwas geändert'} testId="version-stale">
          {sentences(version.stale_reasons)}{' '}
          {editable
            ? version.mode === 'template'
              ? 'Erzeuge den Handlungsplan und die Szenen neu. Vorhandener Text bleibt bis dahin erhalten.'
              : ''
            : 'Die Fassung bleibt unverändert. Mit „Neue Version bearbeiten“ entsteht eine Kopie, die du neu erzeugen kannst.'}
        </Notice>
      ) : null}
      {editable && version.mode === 'template' && policy ? <VersionRolesEditor projectId={projectId} version={version} roles={roles} policy={policy} /> : null}
      {editable && version.mode === 'template' ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant={hasOutline ? 'secondary' : 'primary'}
            icon={<ListTree className="size-3.5" aria-hidden />}
            loading={aiOutline.isPending || outlineRunning}
            disabled={scenesRunning}
            onClick={() => (hasOutline ? setRegenAsk(true) : void startOutline())}
            data-testid="generate-outline"
          >
            {hasOutline ? 'Handlungsplan neu erzeugen' : 'Handlungsplan erzeugen'}
          </Button>
          <Button
            size="sm"
            variant={hasOutline && writtenScenes < totalScenes ? 'primary' : 'secondary'}
            icon={<Sparkles className="size-3.5" aria-hidden />}
            disabled={!hasOutline || outlineRunning}
            loading={aiScenes.isPending || scenesRunning}
            onClick={() => void startScenes()}
            data-testid="generate-scenes"
          >
            {writtenScenes && writtenScenes < totalScenes ? 'Fehlende Szenen schreiben' : 'Szenen schreiben'}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<MessagesSquare className="size-3.5" aria-hidden />}
            disabled={outlineRunning || scenesRunning}
            onClick={() => setExternal(true)}
            title="Handlungsplan oder Szenen in einem externen Chat schreiben lassen (ohne API)"
            data-testid="external-chat"
          >
            Externer Chat
          </Button>
          {totalScenes ? (
            <span className="text-xs text-muted">
              {writtenScenes} von {totalScenes} Szenen geschrieben
            </span>
          ) : null}
          <div className="flex-1" />
          <Button size="sm" variant="ghost" icon={<Plus className="size-3.5" aria-hidden />} loading={addChapter.isPending} onClick={() => addChapter.mutate()}>
            Kapitel hinzufügen
          </Button>
        </div>
      ) : editable ? (
        <Button size="sm" variant="ghost" icon={<Plus className="size-3.5" aria-hidden />} loading={addChapter.isPending} onClick={() => addChapter.mutate()}>
          Kapitel hinzufügen
        </Button>
      ) : null}
      {editable && version.mode === 'template' ? (
        <div className="grid gap-1 sm:grid-cols-2" data-testid="script-ai-targets">
          <div>
            <p className="text-[0.7rem] font-semibold tracking-wide text-subtle uppercase">Handlungsplan</p>
            <AiTargetLine projectId={projectId} kind="outline" params={{ version_id: version.id }} />
          </div>
          <div>
            <p className="text-[0.7rem] font-semibold tracking-wide text-subtle uppercase">Szenen</p>
            <AiTargetLine projectId={projectId} kind="scenes" params={{ version_id: version.id }} />
          </div>
        </div>
      ) : null}
      {outlineJob && (outlineRunning || outlineJob.status === 'failed') ? <InlineJob job={outlineJob} /> : null}
      {scenesJob && (scenesRunning || scenesJob.status === 'failed') ? <InlineJob job={scenesJob} /> : null}
      {aiError ? <ErrorBox error={aiError} compact /> : null}
      {aiOutline.dialog}
      {aiScenes.dialog}
      {addChapter.error ? <ErrorBox error={addChapter.error} compact /> : null}
      <OutlineView version={version} editable={editable} projectId={projectId} />
      {external ? (
        <ExternalChatDialog
          open={external}
          onOpenChange={setExternal}
          projectId={projectId}
          version={version}
          initialTask={hasOutline ? 'chapter' : 'outline'}
          initialChapter={firstOpenChapter(version)}
        />
      ) : null}

      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title={`Entwurf „${version.title}“ löschen?`}
        confirmLabel="Entwurf löschen"
        danger
        onConfirm={async () => {
          await scriptApi.remove(version.id)
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
        }}
      >
        <p>Alle Kapitel und Blöcke dieses Entwurfs werden gelöscht. Freigegebene Versionen bleiben erhalten.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={regenAsk}
        onOpenChange={setRegenAsk}
        title="Handlungsplan neu erzeugen?"
        confirmLabel="Neu erzeugen"
        onConfirm={() => startOutline()}
      >
        <p>
          Der Handlungsplan wird ersetzt.{' '}
          {version.blocks.length
            ? 'Kapitel mit bereits geschriebenem Text bleiben samt ihren Blöcken erhalten; neu geplante Kapitel werden dahinter angefügt. Leere Kapitel werden durch den neuen Plan ersetzt.'
            : 'Die Kapitel werden neu angelegt.'}
        </p>
      </ConfirmDialog>
    </div>
  )
}

export function ChapterTabs({
  chapters,
  current,
  onSelect,
  version,
}: {
  chapters: ScriptChapter[]
  current: string | null
  onSelect: (id: string) => void
  version: ScriptVersionDetail
}) {
  return (
    <div role="tablist" aria-label="Kapitel" className="hw-scroll flex gap-2 overflow-x-auto pb-1">
      {chapters.map((c) => {
        const active = c.id === current
        const n = version.stats.per_chapter[c.id]?.blocks ?? 0
        return (
          <button
            key={c.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onSelect(c.id)}
            className={cn(
              'flex shrink-0 items-center gap-2 rounded-xl border px-3 py-2 text-sm',
              active ? 'border-accent bg-accent-soft' : 'border-line bg-surface-1 hover:border-line-strong',
            )}
            data-testid="chapter-tab"
          >
            <span className="font-medium">
              {c.idx + 1}. {c.title}
            </span>
            <span className="text-xs text-subtle">{n}</span>
          </button>
        )
      })}
    </div>
  )
}

