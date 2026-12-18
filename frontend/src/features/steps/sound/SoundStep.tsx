import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BookOpenCheck, Library, ListMusic, Settings2, SlidersHorizontal, Waves } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { soundApi, soundKeys } from '../../../api/sound'
import { Button } from '../../../components/ui/Button'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { PageSpinner } from '../../../components/ui/Spinner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../../../components/ui/Tabs'
import { useToast } from '../../../components/ui/Toast'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { PRODUCTION_STEP, SOUND_STEP, stepPath } from '../../project/steps'
import { ApprovalPanel } from './ApprovalPanel'
import { AutoPanel } from './AutoPanel'
import { DirectionList } from './DirectionList'
import { LibraryPanel } from './LibraryPanel'
import { SoundSettingsPanel } from './SoundSettingsPanel'
import { SoundTimeline } from './SoundTimeline'

/**
 * Schritt 6 – Soundstudio (optional): Geräusche, Atmosphäre und Musik für Hörspiele planen, finden,
 * prüfen und freigeben. Für Hörbücher ist der Schritt aus und blockiert nichts.
 */
export default function SoundStep({ projectId, project, step }: StepProps) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const toast = useToast()
  const [tab, setTab] = useState('regie')
  const [timelineScene, setTimelineScene] = useState<string | null>(null)
  const overview = useQuery({ queryKey: soundKeys.overview(projectId), queryFn: () => soundApi.overview(projectId) })
  const planId = overview.data?.plan?.id ?? null
  const plan = useQuery({
    queryKey: soundKeys.plan(projectId, planId ?? '-'),
    queryFn: () => soundApi.plan(planId as string),
    enabled: !!planId,
  })
  const enable = useMutation({
    mutationFn: () => soundApi.saveSettings(projectId, { enabled: true }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      toast.success('Soundstudio eingeschaltet')
    },
  })

  const header = (
    <StepHeader
      n={SOUND_STEP}
      info={step}
      projectId={projectId}
      actions={
        <Button
          variant={step?.status === 'freigegeben' || step?.status === 'optional' ? 'primary' : 'secondary'}
          iconRight={<ArrowRight className="size-4" aria-hidden />}
          onClick={() => navigate(stepPath(projectId, PRODUCTION_STEP))}
          data-testid="sound-to-production"
        >
          Zur Produktion
        </Button>
      }
    >
      Geräusche, Atmosphären und Musik werden aus dem freigegebenen Skript geplant: Die KI unterscheidet
      tatsächlich hörbare Geräusche von nur erwähnten oder erinnerten. Gefundene Dateien prüfst du hier, bevor
      sie in die Produktion gehen.
    </StepHeader>
  )

  if (overview.isPending) return <div className="space-y-6">{header}<PageSpinner /></div>
  if (overview.error) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorBox error={overview.error} onRetry={() => void overview.refetch()} />
      </div>
    )
  }
  const o = overview.data
  if (!o.settings.enabled) {
    return (
      <div className="space-y-6">
        {header}
        <EmptyState
          icon={<Waves className="size-10" aria-hidden />}
          title={o.project_kind === 'audiobook' ? 'Für dieses Hörbuch ist das Soundstudio aus' : 'Soundstudio ist ausgeschaltet'}
          className="py-10"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button variant="secondary" loading={enable.isPending} onClick={() => enable.mutate()} data-testid="enable-sound">
                Soundstudio einschalten
              </Button>
              <Button variant="primary" iconRight={<ArrowRight className="size-4" aria-hidden />} onClick={() => navigate(stepPath(projectId, PRODUCTION_STEP))}>
                Weiter zur Produktion
              </Button>
            </div>
          }
        >
          <p data-testid="sound-optional">
            Der Schritt ist optional und blockiert nichts. Hörbücher werden wie bisher nur mit Erzähler und Figurenstimmen
            produziert. Wer möchte, ergänzt Geräusche und Atmosphäre – Online-Suchen bleiben bis zur ausdrücklichen
            Freigabe gesperrt.
          </p>
        </EmptyState>
        {enable.error ? <ErrorBox error={enable.error} compact /> : null}
      </div>
    )
  }
  if (!o.version) {
    return (
      <div className="space-y-6">
        {header}
        <EmptyState
          icon={<BookOpenCheck className="size-10" aria-hidden />}
          title="Erst das Skript freigeben"
          action={<Button onClick={() => navigate(stepPath(projectId, 5))}>Zum Skript</Button>}
        >
          Geräusche werden an Skriptblöcken verankert. Sobald eine Skriptfassung freigegeben ist, kann die Vertonung
          geplant werden.
        </EmptyState>
        <SoundSettingsPanel projectId={projectId} project={project} overview={o} />
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {header}
      {o.test_mode ? (
        <Notice tone="warning" title="Testmodus">
          Geräuschplanung und Anbieter sind Test-Attrappen. Ergebnisse sind nicht für echte Produktionen gedacht.
        </Notice>
      ) : null}
      {o.older_plan && !o.plan ? (
        <Notice tone="info" title={`Plan ${o.older_plan.number} gehört zu einer älteren Skriptfassung`}>
          Beim Anlegen des Plans für Fassung {o.version.number} werden manuelle und bestätigte Ereignisse übernommen.
          Ereignisse an geänderten Blöcken werden als veraltet markiert.
        </Notice>
      ) : null}
      <AutoPanel projectId={projectId} overview={o} plan={plan.data ?? null} />
      {plan.error ? <ErrorBox error={plan.error} onRetry={() => void plan.refetch()} /> : null}
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList label="Bereiche des Soundstudios">
          <TabsTrigger value="regie" testId="tab-regie">
            <ListMusic className="size-4" aria-hidden /> Geräuschregie
          </TabsTrigger>
          <TabsTrigger value="zeitleiste" testId="tab-zeitleiste">
            <SlidersHorizontal className="size-4" aria-hidden /> Zeitleiste
          </TabsTrigger>
          <TabsTrigger value="bibliothek" testId="tab-bibliothek">
            <Library className="size-4" aria-hidden /> Bibliothek
          </TabsTrigger>
          <TabsTrigger value="einstellungen" testId="tab-einstellungen">
            <Settings2 className="size-4" aria-hidden /> Einstellungen
          </TabsTrigger>
        </TabsList>
        <TabsContent value="regie" className="mt-4 space-y-6">
          {plan.data ? (
            <>
              <DirectionList
                projectId={projectId}
                plan={plan.data}
                overview={o}
                onOpenTimeline={(key) => {
                  setTimelineScene(key)
                  setTab('zeitleiste')
                }}
              />
              <ApprovalPanel projectId={projectId} plan={plan.data} />
            </>
          ) : planId ? (
            <PageSpinner />
          ) : (
            <EmptyState title="Noch kein Vertonungsplan" icon={<ListMusic className="size-8" aria-hidden />}>
              Starte oben die Analyse oder „Hörspiel automatisch vertonen“. Du kannst Ereignisse auch von Hand anlegen,
              sobald ein Plan besteht.
            </EmptyState>
          )}
        </TabsContent>
        <TabsContent value="zeitleiste" className="mt-4">
          {plan.data ? (
            <SoundTimeline projectId={projectId} plan={plan.data} overview={o} sceneKey={timelineScene} onSceneChange={setTimelineScene} />
          ) : (
            <EmptyState title="Noch kein Vertonungsplan">Die Zeitleiste zeigt die Spuren einer Szene, sobald ein Plan besteht.</EmptyState>
          )}
        </TabsContent>
        <TabsContent value="bibliothek" className="mt-4">
          <LibraryPanel projectId={projectId} overview={o} />
        </TabsContent>
        <TabsContent value="einstellungen" className="mt-4">
          <SoundSettingsPanel projectId={projectId} project={project} overview={o} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
