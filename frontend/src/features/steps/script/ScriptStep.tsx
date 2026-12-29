import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BadgeCheck, BookOpen, Users, FilePlus2, History, Loader2, PenLine, RotateCcw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { ApiError } from '../../../api/client'
import { scriptApi, speakerApi, voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { ScriptVersionDetail, ScriptVersionSummary } from '../../../api/types'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Spinner } from '../../../components/ui/Spinner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../../../components/ui/Tabs'
import { useToast } from '../../../components/ui/Toast'
import { useJobsOfKind, useProjectJobs } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { SOUND_STEP, stepAfterScript, stepPath } from '../../project/steps'
import { ToolPortal } from '../../project/ToolSlot'
import { CuePanel } from '../resources/CuePanel'
import { AssetsPanel } from './AssetsPanel'
import { BibleView } from './BibleView'
import { NewVersionForm } from './NewVersionForm'
import { RoleLimitCard } from './RoleLimit'
import { ChapterEditor, ChapterTabs, VersionHeader } from './ScriptEditor'
import { approvalBlockers, isScriptSaveKey, saveApprovalBlocker } from './scriptLogic'
import { VersionsPanel } from './VersionsPanel'
import { useCastingHint } from '../voices/useCastingHint'

type Tab = 'fassung' | 'bibel' | 'versionen'

export default function ScriptStep({ projectId, project, step }: StepProps) {
  const next = stepAfterScript(project.sound_enabled)
  const qc = useQueryClient()
  const navigate = useNavigate()
  const toast = useToast()
  const save = useSave()
  const [params, setParams] = useSearchParams()
  const tab = (params.get('tab') as Tab | null) ?? 'fassung'
  const wantedId = params.get('v')
  const [creating, setCreating] = useState(false)
  const casting = useCastingHint(projectId)
  const [approveAsk, setApproveAsk] = useState(false)
  const [chapterId, setChapterId] = useState<string | null>(null)

  const listQ = useQuery({ queryKey: qk.scriptList(projectId), queryFn: () => scriptApi.list(projectId) })
  const bibleQ = useQuery({ queryKey: qk.bible(projectId), queryFn: () => scriptApi.bible(projectId) })
  const speakersQ = useQuery({ queryKey: qk.speakers(projectId), queryFn: () => speakerApi.overview(projectId) })
  const voicesQ = useQuery({ queryKey: qk.voices(projectId), queryFn: () => voiceApi.list(projectId) })
  const assetsQ = useQuery({ queryKey: qk.assets(projectId), queryFn: () => scriptApi.assets(projectId) })
  const jobs = useProjectJobs(projectId)
  const bibleJob = useJobsOfKind(projectId, 'bible')

  const list = listQ.data
  // Aktuelle Fassung: aus der Adresse, sonst der Entwurf, sonst die neueste freigegebene, sonst die neueste.
  const currentId = useMemo(() => {
    if (!list) return null
    if (wantedId && list.versions.some((v) => v.id === wantedId)) return wantedId
    return list.draft_id ?? list.approved_ids[0] ?? list.versions[0]?.id ?? null
  }, [list, wantedId])
  const versionQ = useQuery({
    queryKey: qk.scriptVersion(projectId, currentId ?? '-'),
    queryFn: () => scriptApi.get(currentId as string),
    enabled: !!currentId,
  })
  const version = versionQ.data
  const outlineJob = useJobsOfKind(projectId, 'outline', (j) => j.params.version_id === currentId)
  const scenesJob = useJobsOfKind(projectId, 'scenes', (j) => j.params.version_id === currentId)

  const roles = useMemo(() => speakersQ.data?.roles ?? [], [speakersQ.data])
  const roleNames = useMemo(() => new Map(roles.map((r) => [r.id, r.name])), [roles])
  const voices = voicesQ.data?.voices ?? []
  const chapters = useMemo(() => (version ? [...version.chapters].sort((a, b) => a.idx - b.idx) : []), [version])
  const chapter = chapters.find((c) => c.id === chapterId) ?? chapters[0] ?? null

  const setTab = (t: Tab) =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p)
        n.set('tab', t)
        return n
      },
      { replace: true },
    )
  const open = (v: ScriptVersionSummary | ScriptVersionDetail) => {
    setParams((p) => {
      const n = new URLSearchParams(p)
      n.set('v', v.id)
      n.set('tab', 'fassung')
      return n
    })
    setChapterId(null)
    setCreating(false)
  }

  const fork = useMutation({
    mutationFn: (id: string) => scriptApi.fork(id),
    onSuccess: (v) => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      open(v)
    },
  })
  const approve = useMutation({
    mutationFn: (id: string) => scriptApi.approve(id),
    onSuccess: () => {
      toast.success('Skript freigegeben', 'Diese Version kann jetzt produziert werden.')
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
    },
  })

  const blockers = version ? approvalBlockers(version, roleNames) : []
  const isDraft = version?.status === 'draft'
  // Speicherstand: Fehlgeschlagene Speicherungen sperren die Freigabe, laufende werden vorher abgewartet.
  const saveBlocker = isDraft ? saveApprovalBlocker(save) : null
  const saveFailed = saveBlocker?.kind === 'failed'
  const askApprove = () => {
    // Wartende Eingaben sofort losschicken, während der Dialog offen ist
    void save.flushAll(isScriptSaveKey)
    setApproveAsk(true)
  }
  const confirmApprove = async () => {
    if (!version) return
    // Erst alles speichern und abwarten – sonst könnte die Freigabe ältere Inhalte festschreiben
    if (!(await save.flushAll(isScriptSaveKey))) {
      throw new ApiError(
        0,
        'Ungespeicherte Änderungen – bitte warten oder Fehler beheben.',
        'Mindestens eine Änderung am Skript ist noch nicht gespeichert. Speichere sie erneut (Hinweis über dem Skript) und gib danach frei.',
      )
    }
    await approve.mutateAsync(version.id)
  }
  const hasApproved = !!list?.approved_ids.length
  const primary = (
    <div className="flex flex-wrap gap-2 sm:justify-end">
      {hasApproved ? (
        <Button
          variant={isDraft ? 'secondary' : 'primary'}
          size="lg"
          iconRight={<ArrowRight className="size-4" aria-hidden />}
          onClick={() => navigate(stepPath(projectId, next))}
          data-testid={next === SOUND_STEP ? 'to-soundstudio' : 'to-production'}
        >
          {next === SOUND_STEP ? 'Zum Soundstudio' : 'Zur Produktion'}
        </Button>
      ) : null}
      {isDraft ? (
        <Button
          size="lg"
          icon={<BadgeCheck className="size-4" aria-hidden />}
          disabled={blockers.length > 0 || saveFailed}
          loading={approve.isPending}
          onClick={askApprove}
          aria-describedby={saveFailed ? 'freigabe-speicherfehler' : undefined}
          data-testid="approve-script"
        >
          Skript freigeben
        </Button>
      ) : null}
    </div>
  )

  const loading = listQ.isPending || speakersQ.isPending || voicesQ.isPending
  const showForm = creating || (list && !list.versions.length)

  return (
    <div className="space-y-6">
      <StepHeader n={5} info={step} projectId={projectId} actions={primary}>
        Entwickle die Fortsetzung: Serienbibel aus den Transkripten, Handlungsplan, Szenen – oder importiere ein eigenes Manuskript. Regie-Notizen
        stehen getrennt vom gesprochenen Text, werden nie vorgelesen und verändern die Sprechweise nicht. Erst eine freigegebene Version kann produziert werden.
      </StepHeader>
      <ToolPortal>
        <AssetsPanel projectId={projectId} />
      </ToolPortal>

      {loading ? <Spinner label="Skript wird geladen …" /> : null}
      {listQ.error ? <ErrorBox error={listQ.error} onRetry={() => void listQ.refetch()} /> : null}
      {speakersQ.error ? <ErrorBox error={speakersQ.error} onRetry={() => void speakersQ.refetch()} /> : null}
      {approve.error ? <ErrorBox error={approve.error} onRetry={() => version && approve.mutate(version.id)} /> : null}
      {fork.error ? <ErrorBox error={fork.error} compact /> : null}
      {saveBlocker?.kind === 'failed' ? (
        <div data-testid="approve-save-blocker" id="freigabe-speicherfehler">
          <Notice
            tone="danger"
            title={saveBlocker.message}
            action={
              <Button size="sm" variant="secondary" icon={<RotateCcw className="size-3.5" aria-hidden />} onClick={save.retryAll}>
                Erneut speichern
              </Button>
            }
          >
            {saveBlocker.hint}
          </Notice>
        </div>
      ) : null}
      {list?.role_policy ? <RoleLimitCard projectId={projectId} saved={project.existing_roles_only ?? false} policy={list.role_policy} /> : null}
      {casting.hint ? (
        <div data-testid="casting-hint">
          <Notice
            tone={casting.overview?.summary.script_missing ? 'warning' : 'info'}
            icon={<Users className="size-4" aria-hidden />}
            title="Besetzung unvollständig"
            action={
              <Button size="sm" variant="secondary" iconRight={<ArrowRight className="size-3.5" aria-hidden />} onClick={() => navigate(`${stepPath(projectId, 4)}#besetzung`)}>
                Besetzung prüfen
              </Button>
            }
          >
            {casting.hint}.{' '}
            {list?.role_policy?.existing_roles_only
              ? 'Neue Rollen entstehen nicht automatisch – besetze die vorhandenen in Schritt 4.'
              : 'Neue Figuren aus Serienbibel und Handlungsplan bekommen in Schritt 4 eine Rolle, eine Stimmvorgabe und Stimmvarianten.'}
          </Notice>
        </div>
      ) : null}
      {isDraft && blockers.length && version.blocks.length ? (
        <div data-testid="approve-blockers">
          <Notice tone="warning" title="Noch nicht freigabebereit">
            <ul className="list-disc pl-4">
              {blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          </Notice>
        </div>
      ) : null}

      {list ? (
        <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)}>
          <TabsList label="Bereiche des Skripts">
            <TabsTrigger value="fassung">
              <PenLine className="size-4" aria-hidden /> Fassung
            </TabsTrigger>
            <TabsTrigger value="bibel">
              <BookOpen className="size-4" aria-hidden /> Serienbibel
            </TabsTrigger>
            <TabsTrigger value="versionen">
              <History className="size-4" aria-hidden /> Versionen ({list.versions.length})
            </TabsTrigger>
          </TabsList>

          <TabsContent value="fassung" className="space-y-5 pt-5">
            {showForm ? (
              <section className="space-y-3" aria-labelledby="new-version-title">
                <h2 id="new-version-title" className="font-display text-xl font-semibold">
                  Neue Fassung anlegen
                </h2>
                {!list.versions.length ? (
                  <p className="text-sm text-muted">
                    Wähle, wie die Fortsetzung entstehen soll. Für eine neu geschriebene Fortsetzung erzeugst du danach den Handlungsplan und die Szenen.
                  </p>
                ) : null}
                <NewVersionForm
                  projectId={projectId}
                  roles={roles}
                  policy={list.role_policy}
                  onCreated={(v) => {
                    void qc.invalidateQueries({ queryKey: ['p', projectId] })
                    open(v)
                  }}
                  onCancel={list.versions.length ? () => setCreating(false) : undefined}
                />
              </section>
            ) : version ? (
              <>
                <VersionHeader
                  projectId={projectId}
                  version={version}
                  roles={roles}
                  policy={list.role_policy}
                  outlineJob={outlineJob.latest}
                  scenesJob={scenesJob.latest}
                  onFork={() => fork.mutate(version.id)}
                  forking={fork.isPending}
                />
                {!list.draft_id ? (
                  <div className="flex justify-end">
                    <Button size="sm" variant="ghost" icon={<FilePlus2 className="size-4" aria-hidden />} onClick={() => setCreating(true)}>
                      Ganz neue Fassung anlegen
                    </Button>
                  </div>
                ) : null}
                {version.status === 'approved' ? (
                  <Notice tone="success" title={`Version ${version.number} ist freigegeben`}>
                    Freigegebene Versionen sind schreibgeschützt. Für Änderungen „Neue Version bearbeiten“ wählen – die Freigabe bleibt erhalten.
                  </Notice>
                ) : null}
                {chapters.length ? <CuePanel projectId={projectId} versionId={version.id} layer="script" editable={isDraft} /> : null}
                {chapters.length ? (
                  <>
                    <ChapterTabs chapters={chapters} current={chapter?.id ?? null} onSelect={setChapterId} version={version} />
                    {chapter ? (
                      <ChapterEditor
                        key={chapter.id}
                        projectId={projectId}
                        version={version}
                        chapter={chapter}
                        roles={roles}
                        voices={voices}
                        assets={assetsQ.data ?? []}
                        editable={isDraft}
                        jobs={jobs.data ?? []}
                      />
                    ) : null}
                  </>
                ) : (
                  <EmptyState icon={<PenLine className="size-7" aria-hidden />} title="Noch keine Kapitel">
                    {version.mode === 'template'
                      ? 'Erzeuge zuerst den Handlungsplan – daraus entstehen die Kapitel.'
                      : 'Füge ein Kapitel hinzu oder importiere einen Text.'}
                  </EmptyState>
                )}
              </>
            ) : versionQ.isPending ? (
              <Spinner label="Fassung wird geladen …" />
            ) : versionQ.error ? (
              <ErrorBox error={versionQ.error} onRetry={() => void versionQ.refetch()} />
            ) : null}
          </TabsContent>

          <TabsContent value="bibel" className="pt-5">
            {bibleQ.error ? <ErrorBox error={bibleQ.error} onRetry={() => void bibleQ.refetch()} /> : null}
            <BibleView projectId={projectId} bible={bibleQ.data} job={bibleJob.latest} />
          </TabsContent>

          <TabsContent value="versionen" className="pt-5">
            <VersionsPanel projectId={projectId} list={list} currentId={currentId} roles={roles} onOpen={open} />
          </TabsContent>
        </Tabs>
      ) : null}

      <ConfirmDialog
        open={approveAsk}
        onOpenChange={setApproveAsk}
        title={version ? `Version ${version.number} „${version.title}“ freigeben?` : 'Skript freigeben?'}
        confirmLabel="Skript freigeben"
        confirmDisabled={saveFailed}
        onConfirm={confirmApprove}
      >
        <p>
          Die Version wird schreibgeschützt und kann danach als Hörbuch produziert werden. Spätere Änderungen entstehen in einer neuen Version;
          diese Freigabe bleibt erhalten.
        </p>
        {version ? (
          <p className="mt-2 text-sm text-muted">
            {version.blocks.length} Blöcke · {version.stats.words} Wörter · {version.chapters.length} Kapitel
          </p>
        ) : null}
        {saveBlocker ? (
          <p
            role="status"
            className={saveBlocker.kind === 'failed' ? 'mt-2 font-medium text-danger' : 'mt-2 inline-flex items-center gap-1.5 font-medium text-fg'}
            data-testid="approve-save-state"
          >
            {saveBlocker.kind === 'pending' ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : null}
            {saveBlocker.message} {saveBlocker.kind === 'failed' ? saveBlocker.hint : null}
          </p>
        ) : null}
      </ConfirmDialog>
    </div>
  )
}
