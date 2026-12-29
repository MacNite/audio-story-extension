import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, AudioLines, Play, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { DiarizeOptions, DiarizePreset, DiarizePreview, Source, SpeakerOverview, SpeakerSource } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { formatDuration, plural } from '../../../lib/format'
import { voiceTrack } from '../common'
import { useAnalysisForm } from './useAnalysisForm'

export function AnalysisFields({ form, analysis }: { form: ReturnType<typeof useAnalysisForm>; analysis: SpeakerOverview['analysis'] }) {
  const info = analysis.presets.find((p) => p.key === form.preset)
  const missing = analysis.presets.filter((p) => !p.installed)
  // Eigenes Modell in der Serverkonfiguration: bleibt wählbar, solange das Projekt keine Stufe gespeichert hat
  const custom = !analysis.preset && !analysis.default.preset && analysis.default.installed ? analysis.default : null
  const help = info
    ? `${info.help} Modell: ${info.model}.`
    : custom
      ? `Auf dem Server eingestellt. Modell: ${custom.model}.`
      : 'Noch kein Modell installiert – siehe Einrichtung.'
  return (
    <div className="w-full space-y-4 text-left text-fg">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Genauigkeit" help={help}>
          {({ id, describedBy }) => (
            <Select
              id={id}
              aria-describedby={describedBy}
              value={form.preset ?? ''}
              onChange={(e) => form.setPicked((e.target.value || null) as DiarizePreset | null)}
              data-testid="diarize-preset"
            >
              {custom ? <option value="">Servereinstellung</option> : form.preset ? null : <option value="">Kein Modell installiert</option>}
              {analysis.presets.map((p) => (
                <option key={p.key} value={p.key} disabled={!p.installed}>
                  {p.label}
                  {p.installed ? '' : ' (Modell fehlt)'}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field
          label="Erwartete Stimmen je Folge (optional)"
          help="Nur ein Richtwert: Weicht das Ergebnis ab, bekommst du einen Hinweis. Es wird nichts zwangsweise zusammengelegt."
          error={form.expected === null ? 'Bitte eine ganze Zahl von 1 bis 50 eingeben oder leer lassen.' : null}
        >
          {({ id, describedBy }) => (
            <Input
              id={id}
              aria-describedby={describedBy}
              aria-invalid={form.expected === null || undefined}
              inputMode="numeric"
              value={form.text}
              onChange={(e) => form.setRaw(e.target.value)}
              className="w-28"
              placeholder="offen"
              data-testid="expected-speakers"
            />
          )}
        </Field>
      </div>
      {missing.length ? (
        <p className="text-xs text-muted">Fehlende Modelle ({missing.map((p) => p.label).join(', ')}) lädst du unter Einrichtung → Modelle.</p>
      ) : null}
      {analysis.isolation_available ? (
        <Checkbox
          checked={form.isolated}
          onCheckedChange={form.setIsolated}
          testId="diarize-isolated"
          label={
            <>
              Dialogspur analysieren <Badge tone="info">Experimentell</Badge>
              <span className="mt-0.5 block text-xs text-muted">
                Trennt vorher Stimmen von Musik und Geräuschen. In unseren Messungen war das Ergebnis meist schlechter – nur bei Folgen mit
                durchgehend lauter Musik ausprobieren. Dauert länger, das Original bleibt unverändert.
              </span>
            </>
          }
        />
      ) : null}
    </div>
  )
}

/** Neue Analyse mit Vorschau, was erhalten bleibt. */
export function RediarizeDialog({
  projectId,
  analysis,
  sources,
  open,
  onOpenChange,
  onStart,
  first = false,
}: {
  projectId: string
  analysis: SpeakerOverview['analysis']
  sources: SpeakerSource[]
  open: boolean
  onOpenChange: (o: boolean) => void
  onStart: (o: DiarizeOptions) => Promise<unknown>
  /** Bisher keine Folge analysiert: Vorschläge zur Handarbeit ergänzen */
  first?: boolean
}) {
  const form = useAnalysisForm(analysis)
  const [only, setOnly] = useState('')
  // Freigabe zum Überschreiben geleerter Abschnitte: gilt nur für genau die Vorschau, zu der sie erteilt wurde
  const [approved, setApproved] = useState<DiarizePreview | null>(null)
  const preview = useQuery({
    queryKey: qk.diarizePreview(projectId, only),
    queryFn: () => speakerApi.diarizePreview(projectId, only ? [only] : undefined),
    enabled: open,
  })
  const p = preview.data
  const current = p && !preview.isFetching && !preview.error ? p : null
  const reopen = !!p?.empty_segments && approved === p
  const change = (o: boolean) => {
    setApproved(null)
    onOpenChange(o)
  }
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={change}
      title={first ? 'Sprecher automatisch erkennen?' : 'Sprecher neu erkennen?'}
      confirmLabel={first ? 'Erkennen' : 'Neu erkennen'}
      confirmDisabled={!form.options || !current}
      testId="rediarize-dialog"
      onConfirm={() => onStart({ ...form.options, reopen_empty: reopen, ...(only ? { source_ids: [only] } : {}) })}
    >
      {preview.isPending ? <Spinner label="Auswirkungen werden ermittelt …" /> : null}
      {preview.error ? <ErrorBox error={preview.error} compact onRetry={() => void preview.refetch()} /> : null}
      {p ? (
        <div className="space-y-1 rounded-lg border border-line bg-surface-2 p-3 text-fg" data-testid="rediarize-preview">
          <p>
            <strong>Bleibt erhalten:</strong> {plural(p.kept_segments, 'Abschnitt', 'Abschnitte')} mit deinen Entscheidungen
            {p.protected_speakers ? `, darunter ${plural(p.protected_speakers, 'geprüfter Sprecher', 'geprüfte Sprecher')}` : ''}. Namen, Rollen
            und Hörproben bleiben, solange die Stimme wiedergefunden wird.
          </p>
          <p>
            <strong>Wird neu berechnet:</strong> {plural(p.recomputed_segments, 'automatischer Abschnitt', 'automatische Abschnitte')}.
          </p>
          {p.empty_segments ? (
            <Checkbox
              checked={reopen}
              onCheckedChange={(on) => setApproved(on ? p : null)}
              testId="reopen-empty"
              label={`${plural(p.empty_segments, 'von Hand geleerten Abschnitt', 'von Hand geleerte Abschnitte')} wieder automatisch zuordnen (sonst bleiben sie leer)`}
            />
          ) : null}
          <p className="text-muted">Danach kannst du die Analyse mit „Rückgängig“ vollständig zurücknehmen.</p>
        </div>
      ) : null}
      {sources.length > 1 ? (
        <Field label="Welche Folgen?">
          {({ id }) => (
            <Select id={id} value={only} onChange={(e) => {
                setApproved(null)
                setOnly(e.target.value)
              }}>
              <option value="">Alle Folgen</option>
              {sources.map((s) => (
                <option key={s.id} value={s.id}>
                  Nur „{s.name}“
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <AnalysisFields form={form} analysis={analysis} />
    </ConfirmDialog>
  )
}

/** Je Folge: erkannte Stimmen, Abweichung von der Erwartung, verwendetes Modell, Dialogspur. */
export function SourceList({
  projectId,
  sources,
  sourceById,
  analysis,
}: {
  projectId: string
  sources: SpeakerSource[]
  sourceById: Map<string, Source>
  analysis: SpeakerOverview['analysis']
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const jobs = useJobsOfKind(projectId, 'isolate_dialogue')
  const make = useMutation({
    mutationFn: (id: string) => speakerApi.makeDialogue(id),
    onSuccess: (job) => upsertJob(qc, job),
  })
  const remove = useMutation({
    mutationFn: (id: string) => speakerApi.deleteDialogue(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.speakers(projectId) }),
  })
  const shown = sources.filter((s) => s.analyzed)
  if (!shown.length) return null
  const hints = shown.filter((s) => s.hint)
  const label = (s: SpeakerSource) => analysis.presets.find((p) => p.key === s.preset)?.label ?? s.model
  return (
    <div className="space-y-2">
      {hints.length ? (
        <Notice tone="warning" title="Andere Stimmenzahl als erwartet" testId="count-hint">
          <ul className="space-y-1">
            {hints.slice(0, 3).map((s) => (
              <li key={s.id}>
                <strong>{s.name}:</strong> {s.hint}
              </li>
            ))}
            {hints.length > 3 ? <li>und {plural(hints.length - 3, 'weitere Folge', 'weitere Folgen')} (siehe unten)</li> : null}
          </ul>
        </Notice>
      ) : null}
      <details className="rounded-xl border border-line bg-surface-1" data-testid="source-analysis">
        <summary className="cursor-pointer px-4 py-2.5 text-sm font-medium">
          Ergebnis je Folge <span className="font-normal text-muted">– Stimmenzahl, Modell, Dialogspur</span>
        </summary>
        <ul className="hw-scroll max-h-96 divide-y divide-line overflow-y-auto border-t border-line">
          {shown.map((s) => {
          const src = sourceById.get(s.id)
          return (
            <li key={s.id} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-2.5 text-sm">
              <div className="min-w-0 flex-1 basis-56">
                <p className="truncate font-medium">{s.name}</p>
                <p className="text-xs text-muted">
                  {plural(s.speakers, 'Stimme', 'Stimmen')} · {formatDuration(s.duration)}
                  {label(s) ? ` · ${label(s)}` : ''}
                  {s.isolated ? ' · auf Dialogspur' : ''}
                </p>
                {s.hint ? (
                  <p className="mt-1 flex items-start gap-1.5 text-xs text-warning" >
                    <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden /> {s.hint}
                  </p>
                ) : null}
              </div>
              {src && s.dialogue_track ? (
                <div className="flex items-center gap-1">
                  <Button size="sm" variant="ghost" icon={<Play className="size-3.5" aria-hidden />} onClick={() => player.load(voiceTrack(src, true))}>
                    Dialogspur
                  </Button>
                  <IconButton size="sm" label={`Dialogspur von „${s.name}“ löschen`} onClick={() => remove.mutate(s.id)}>
                    <Trash2 className="size-3.5" aria-hidden />
                  </IconButton>
                </div>
              ) : src && analysis.isolation_available ? (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<AudioLines className="size-3.5" aria-hidden />}
                  disabled={isActive(jobs.active)}
                  loading={make.isPending && make.variables === s.id}
                  onClick={() => make.mutate(s.id)}
                  title="Experimentell: Stimmen ohne Musik und Geräusche zum Anhören. Das Original bleibt unverändert."
                >
                  Dialogspur erzeugen
                </Button>
              ) : null}
            </li>
          )
        })}
        </ul>
      </details>
      <InlineJob job={jobs.latest} />
      {make.error || remove.error ? <ErrorBox error={make.error ?? remove.error} compact /> : null}
    </div>
  )
}
