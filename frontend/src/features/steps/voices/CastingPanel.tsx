/**
 * Besetzungsabgleich (Schritt 4): Rollen, Figuren der Serienbibel und Personen aus dem Handlungsplan
 * in einer Liste. Wer noch keine Rolle oder Stimme hat, wird sichtbar; aus Beschreibungen entstehen
 * Stimmvorgaben (Regeln oder Text-KI) und daraus Stimmvarianten. Anhören, Auswählen und Bestätigen
 * bleiben bewusste Schritte in der jeweiligen Rollenkarte.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { EyeOff, Eye, Link2, PenLine, Sparkles, UserPlus, Users, Wand2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { castingApi, speakerApi, voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { CastingOverview, CastingPerson, Job } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { AiTargetLine } from '../../../components/textai/AiStart'
import { useAiStart } from '../../../components/textai/useAiStart'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Select, Textarea } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { cn } from '../../../lib/cn'
import {
  briefOriginLabel,
  castingHint,
  defaultSelection,
  hasBrief,
  matchLabel,
  needsWork,
  originLabel,
  planSelection,
  roleAnchor,
  sortPersons,
  STATUS_ORDER,
  STATUS_TONE,
  usageText,
} from './castingLogic'

function BriefEditor({
  projectId,
  person,
  bibleNames,
  onDone,
}: {
  projectId: string
  person: CastingPerson
  bibleNames: string[]
  onDone: () => void
}) {
  const qc = useQueryClient()
  const [instruct, setInstruct] = useState(person.brief.instruct)
  const [sample, setSample] = useState(person.brief.sample)
  const [link, setLink] = useState(person.linked_name ?? '')
  const save = useMutation({
    mutationFn: async () => {
      const roleId = person.role_id as string
      const body: Parameters<typeof speakerApi.patchRole>[1] = {}
      if (instruct !== person.brief.instruct || sample !== person.brief.sample) {
        body.voice_instruct = instruct
        body.voice_sample = sample
      }
      if (link !== (person.linked_name ?? '')) body.bible_name = link
      if (Object.keys(body).length) await speakerApi.patchRole(roleId, body)
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      onDone()
    },
  })
  // Verknüpfbar: Figuren ohne Rolle sowie die aktuell zugeordnete
  const options = Array.from(new Set([...(person.bible_name ? [person.bible_name] : []), ...bibleNames]))
  return (
    <div className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="brief-editor">
      <Field label="Stimmbeschreibung" help="Alter, Klangfarbe, Tempo, Haltung – so wie du es einer Sprecherin beschreiben würdest.">
        {({ id, describedBy }) => (
          <Textarea
            id={id}
            aria-describedby={describedBy}
            value={instruct}
            maxLength={1000}
            rows={3}
            onChange={(e) => setInstruct(e.target.value)}
            data-testid="brief-instruct"
          />
        )}
      </Field>
      <Field label="Probesatz" help="Wird in den Hörproben gesprochen und später als Referenztext genutzt. Ohne Regieanweisungen in Klammern.">
        {({ id, describedBy }) => (
          <Textarea
            id={id}
            aria-describedby={describedBy}
            value={sample}
            maxLength={500}
            rows={2}
            onChange={(e) => setSample(e.target.value)}
            data-testid="brief-sample"
          />
        )}
      </Field>
      {options.length ? (
        <Field label="Figur in der Serienbibel" help="Verknüpfe die Rolle, wenn der Name in der Bibel anders geschrieben ist.">
          {({ id, describedBy }) => (
            <Select id={id} aria-describedby={describedBy} value={link} onChange={(e) => setLink(e.target.value)} className="w-auto">
              <option value="">{person.bible_match && person.bible_match !== 'linked' ? `automatisch (${person.bible_name})` : 'keine Verknüpfung'}</option>
              {options.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      {save.error ? <ErrorBox error={save.error} compact /> : null}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="primary" loading={save.isPending} onClick={() => save.mutate()} data-testid="brief-save">
          Speichern
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Abbrechen
        </Button>
      </div>
    </div>
  )
}

function PersonRow({
  projectId,
  person,
  label,
  selected,
  onSelect,
  bibleNames,
  onIgnore,
  ignoring,
}: {
  projectId: string
  person: CastingPerson
  label: string
  selected: boolean
  onSelect: (v: boolean) => void
  bibleNames: string[]
  onIgnore: (ignored: boolean) => void
  ignoring: boolean
}) {
  const [editing, setEditing] = useState(false)
  const p = person
  const description = p.bible_description || p.description
  const origin = originLabel(p)
  const match = matchLabel(p)
  const briefFrom = briefOriginLabel(p.brief.origin)
  return (
    <li
      className={cn('space-y-2 px-4 py-3', p.ignored && 'opacity-70')}
      data-testid="casting-person"
      data-name={p.name}
      data-status={p.status}
      style={p.color ? { boxShadow: `inset 3px 0 0 ${p.color}` } : undefined}
    >
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1.5">
        <Checkbox
          checked={selected}
          onCheckedChange={onSelect}
          disabled={p.ignored || p.status === 'ready' || p.status === 'locked'}
          label={<span className="font-semibold">{p.name}</span>}
          testId="casting-select"
          className="min-w-[min(100%,12rem)] flex-1"
        />
        <Badge tone={STATUS_TONE[p.status]}>{label}</Badge>
        {p.role_kind === 'narrator' ? <Badge tone="accent">Erzähler</Badge> : null}
        {p.ignored ? <Badge>ausgeblendet</Badge> : null}
      </div>
      <p className="text-xs text-muted">
        {[usageText(p), origin, match].filter(Boolean).join(' · ')}
        {p.voice ? ` · Stimme „${p.voice.name}“${p.voice.candidates ? `, ${p.voice.candidates} Varianten` : ''}` : ''}
      </p>
      {description ? <p className="line-clamp-2 text-sm text-fg/90">{description}</p> : null}
      {p.role_id && !editing ? (
        hasBrief(p) ? (
          <div className="rounded-lg bg-surface-2 px-3 py-2 text-sm" data-testid="casting-brief">
            <p className="text-xs font-semibold text-muted">Stimmvorgabe{briefFrom ? ` (${briefFrom})` : ''}</p>
            <p>{p.brief.instruct}</p>
            <p className="mt-1 text-xs text-muted">Probesatz: „{p.brief.sample}“</p>
          </div>
        ) : (
          <p className="text-xs text-subtle">Noch keine Stimmvorgabe – entsteht beim Entwerfen automatisch aus der Beschreibung.</p>
        )
      ) : null}
      {p.reference_required && p.status === 'voice_missing' ? (
        <p className="text-xs text-info">Hat Hörproben aus Schritt 3 – die Stimme entsteht unten in der Rollenkarte als Referenzstimme.</p>
      ) : null}
      {editing ? <BriefEditor projectId={projectId} person={p} bibleNames={bibleNames} onDone={() => setEditing(false)} /> : null}
      <div className="flex flex-wrap gap-1.5">
        {p.role_id && !editing ? (
          <Button size="sm" variant="ghost" icon={<PenLine className="size-3.5" aria-hidden />} onClick={() => setEditing(true)} aria-label={`Stimmvorgabe von ${p.name} bearbeiten`}>
            Vorgabe bearbeiten
          </Button>
        ) : null}
        {p.role_id ? (
          <Button
            size="sm"
            variant="ghost"
            icon={<Link2 className="size-3.5" aria-hidden />}
            onClick={() => document.getElementById(roleAnchor(p.role_id as string))?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
            aria-label={`Zur Stimme von ${p.name}`}
          >
            Zur Stimme
          </Button>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            loading={ignoring}
            icon={p.ignored ? <Eye className="size-3.5" aria-hidden /> : <EyeOff className="size-3.5" aria-hidden />}
            onClick={() => onIgnore(!p.ignored)}
            aria-label={p.ignored ? `${p.name} wieder einblenden` : `${p.name} ausblenden (spricht nicht)`}
            data-testid="casting-ignore"
          >
            {p.ignored ? 'Wieder einblenden' : 'Ausblenden – spricht nicht'}
          </Button>
        )}
      </div>
    </li>
  )
}

export function CastingPanel({ projectId }: { projectId: string }) {
  const qc = useQueryClient()
  const toast = useToast()
  const ai = useAiStart()
  const q = useQuery({ queryKey: qk.casting(projectId), queryFn: () => castingApi.overview(projectId) })
  // Stimmen ändern sich auch in den Rollenkarten (Auswählen, Bestätigen, Sperren): Abgleich nachziehen.
  // Gleicher Schlüssel wie in VoicesStep – geteilter Cache, keine zusätzliche Abfrage.
  const voicesQ = useQuery({ queryKey: qk.voices(projectId), queryFn: () => voiceApi.list(projectId) })
  const seen = useRef(0)
  useEffect(() => {
    const t = voicesQ.dataUpdatedAt
    if (!t) return
    if (seen.current && t !== seen.current) void qc.invalidateQueries({ queryKey: qk.casting(projectId) })
    seen.current = t
  }, [voicesQ.dataUpdatedAt, qc, projectId])
  const location = useLocation()
  const loaded = !!q.data
  useEffect(() => {
    // Sprung aus Skript oder Bibel („Besetzung prüfen“)
    if (loaded && location.hash === '#besetzung') document.getElementById('besetzung')?.scrollIntoView({ block: 'start' })
  }, [loaded, location.hash])
  const [picked, setPicked] = useState<Set<string> | null>(null)
  const [overwrite, setOverwrite] = useState(false)
  const [count, setCount] = useState(2)
  const [aiError, setAiError] = useState<unknown>(null)
  const briefJob = useJobsOfKind(projectId, 'voice_briefs')
  const designJobs = useJobsOfKind(projectId, 'voice_design')
  const persons = useMemo(() => sortPersons(q.data?.persons ?? []), [q.data])
  const existingOnly = !!q.data?.existing_roles_only
  const selected = useMemo(() => {
    const base = picked ?? defaultSelection(persons, existingOnly)
    // nur, was noch auswählbar ist (Status kann sich durch Live-Ereignisse ändern)
    return new Set(persons.filter((p) => base.has(p.key) && !p.ignored && p.status !== 'ready' && p.status !== 'locked').map((p) => p.key))
  }, [picked, persons, existingOnly])
  const plan = useMemo(() => planSelection(persons, selected, existingOnly), [persons, selected, existingOnly])
  const freeBibleNames = useMemo(() => persons.filter((p) => !p.role_id && p.bible_name).map((p) => p.bible_name as string), [persons])

  const setOverview = (ov: Partial<CastingOverview>) => {
    if (ov.persons && ov.summary) qc.setQueryData(qk.casting(projectId), { ...q.data, ...ov } as CastingOverview)
  }
  const refreshAll = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })
  const toggle = (key: string, v: boolean) => {
    const next = new Set(selected)
    if (v) next.add(key)
    else next.delete(key)
    setPicked(next)
  }

  const createRoles = useMutation({
    mutationFn: async () => {
      let n = 0
      if (plan.createFromBible.length) {
        const r = await castingApi.rolesFromBible(projectId, plan.createFromBible)
        n += r.created.length
      }
      const manual: string[] = []
      for (const name of plan.createManual) {
        const role = await speakerApi.createRole(projectId, { name, kind: 'character' })
        manual.push(role.id)
      }
      // Namen nur aus dem Handlungsplan: Regelvorgabe gleich mit anlegen (wie bei Bibel-Figuren)
      if (manual.length) await castingApi.briefs(projectId, { role_ids: manual, method: 'rules' })
      return n + manual.length
    },
    onSuccess: (n) => {
      toast.success(n === 1 ? 'Rolle angelegt' : `${n} Rollen angelegt`, 'Mit Stimmvorgabe – jetzt Stimmen entwerfen oder die Vorgabe anpassen.')
      refreshAll()
    },
  })
  const ignore = useMutation({
    mutationFn: ({ name, ignored }: { name: string; ignored: boolean }) => castingApi.ignore(projectId, name, ignored),
    onSuccess: (ov) => setOverview(ov),
  })
  const rules = useMutation({
    mutationFn: () => castingApi.briefs(projectId, { role_ids: plan.briefRoles, method: 'rules', overwrite }),
    onSuccess: (r) => {
      setOverview(r)
      toast.success(
        r.updated === 1 ? '1 Stimmvorgabe erstellt' : `${r.updated} Stimmvorgaben erstellt`,
        r.updated < plan.briefRoles.length ? 'Bearbeitete Vorgaben bleiben erhalten (siehe „Bearbeitete Vorgaben ersetzen“).' : undefined,
      )
      refreshAll()
    },
  })
  const startAi = () => {
    setAiError(null)
    const roleIds = plan.briefRoles
    void ai.start({
      projectId,
      kind: 'voice_briefs',
      // exakt die Auftragsparameter des Servers – die Freigabe bindet an sie
      params: { role_ids: roleIds, overwrite },
      start: async (planId) => {
        const r = await castingApi.briefs(projectId, { role_ids: roleIds, method: 'ai', overwrite }, planId ?? undefined)
        return r.job as Job
      },
      onError: setAiError,
    })
  }
  const design = useMutation({
    mutationFn: () => castingApi.designVoices(projectId, plan.designRoles, count),
    onSuccess: (r) => {
      for (const s of r.started) upsertJob(qc, s.job)
      const skipped = r.skipped.map((s) => `${s.name}: ${s.reason}`).join('; ')
      if (r.started.length) {
        toast.success(
          r.started.length === 1 ? 'Stimmentwurf gestartet' : `${r.started.length} Stimmentwürfe gestartet`,
          `Die Varianten erscheinen in den Rollenkarten unten – anhören, auswählen, bestätigen.${skipped ? ` Übersprungen: ${skipped}` : ''}`,
        )
      } else toast.info('Nichts zu entwerfen', skipped || undefined)
      refreshAll()
    },
  })

  if (q.isPending) return <Spinner label="Besetzung wird abgeglichen …" />
  if (q.error) return <ErrorBox error={q.error} onRetry={() => void q.refetch()} />
  const ov = q.data
  if (!ov.persons.length) return null
  const open = persons.filter(needsWork)
  const done = persons.filter((p) => !needsWork(p) && !p.ignored)
  const hidden = persons.filter((p) => p.ignored)
  const hint = castingHint(ov)
  const runningDesigns = designJobs.all.filter((j) => isActive(j)).length
  const nCreate = plan.createFromBible.length + plan.createManual.length
  const busy = createRoles.isPending || rules.isPending || design.isPending || ai.isPending
  const row = (p: CastingPerson) => (
    <PersonRow
      key={p.key}
      projectId={projectId}
      person={p}
      label={ov.status_labels[p.status]}
      selected={selected.has(p.key)}
      onSelect={(v) => toggle(p.key, v)}
      bibleNames={freeBibleNames}
      onIgnore={(ignored) => ignore.mutate({ name: p.name, ignored })}
      ignoring={ignore.isPending && ignore.variables?.name === p.name}
    />
  )

  return (
    <section id="besetzung" aria-labelledby="casting-title" className="hw-card scroll-mt-20 overflow-hidden" data-testid="casting-panel">
      <header className="space-y-2 border-b border-line px-4 py-3">
        <h2 id="casting-title" className="flex items-center gap-2 font-display text-xl font-semibold">
          <Users className="size-5 text-accent-text" aria-hidden /> Besetzungsabgleich
        </h2>
        <p className="text-sm text-muted">
          Vergleicht deine Rollen mit den Figuren der Serienbibel und den Personen im Handlungsplan. Wer noch keine Stimme hat, bekommt aus
          seiner Beschreibung eine Stimmvorgabe – daraus entstehen Stimmvarianten zum Anhören.
        </p>
        <div className="flex flex-wrap gap-1.5" data-testid="casting-summary">
          {STATUS_ORDER.filter((s) => ov.summary[s]).map((s) => (
            <Badge key={s} tone={STATUS_TONE[s]}>
              {ov.summary[s]} × {ov.status_labels[s]}
            </Badge>
          ))}
          {ov.summary.ignored ? <Badge>{ov.summary.ignored} ausgeblendet</Badge> : null}
        </div>
      </header>
      <div className="space-y-3 px-4 py-3">
        {ov.summary.script_missing ? (
          <Notice tone="warning" title="Das Skript wartet auf Stimmen" testId="casting-script-missing">
            {ov.summary.script_missing === 1 ? 'Eine Rolle spricht' : `${ov.summary.script_missing} Rollen sprechen`} im aktuellen Skript
            {ov.script ? ` (Fassung ${ov.script.number})` : ''}, {ov.summary.script_missing === 1 ? 'hat' : 'haben'} aber noch keine bestätigte
            Stimme. Ohne sie lässt sich das Skript nicht freigeben.
          </Notice>
        ) : null}
        {existingOnly && ov.summary.role_missing ? (
          <Notice tone="info" title="Nur vorhandene Rollen" testId="casting-existing-only">
            In Schritt 5 ist „Nur vorhandene Rollen verwenden“ eingeschaltet. Aus Serienbibel und Handlungsplan entstehen deshalb keine neuen Rollen.
            Lege sie bei Bedarf selbst in Schritt 3 an.
          </Notice>
        ) : null}
        {!hint ? (
          <Notice tone="success" title="Alle Personen sind besetzt" testId="casting-complete">
            Jede Rolle hat eine bestätigte Stimme.
          </Notice>
        ) : null}
        {open.length ? (
          <div className="space-y-2 rounded-xl border border-line bg-surface-1 p-3" role="group" aria-label="Aktionen für die Auswahl">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted" aria-live="polite">
                {selected.size} ausgewählt
              </span>
              <Button size="sm" variant="subtle" onClick={() => setPicked(new Set(open.filter((p) => p.status !== 'locked').map((p) => p.key)))}>
                Alle offenen
              </Button>
              <Button size="sm" variant="subtle" onClick={() => setPicked(new Set())}>
                Keine
              </Button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {nCreate ? (
                <Button size="sm" icon={<UserPlus className="size-3.5" aria-hidden />} loading={createRoles.isPending} disabled={busy} onClick={() => createRoles.mutate()} data-testid="casting-create-roles">
                  Als Rolle anlegen ({nCreate})
                </Button>
              ) : null}
              <Button size="sm" icon={<PenLine className="size-3.5" aria-hidden />} loading={rules.isPending} disabled={busy || !plan.briefRoles.length} onClick={() => rules.mutate()} data-testid="casting-briefs-rules">
                Vorgaben aus Beschreibungen ({plan.briefRoles.length})
              </Button>
              <Button
                size="sm"
                icon={<Sparkles className="size-3.5" aria-hidden />}
                loading={ai.isPending || isActive(briefJob.active)}
                disabled={busy || isActive(briefJob.active) || !plan.briefRoles.length}
                onClick={startAi}
                data-testid="casting-briefs-ai"
              >
                Vorgaben mit Text-KI ({plan.briefRoles.length})
              </Button>
              <span className="flex items-center gap-1.5 sm:ml-auto">
                <Select value={count} onChange={(e) => setCount(Number(e.target.value))} className="w-auto py-1.5" aria-label="Varianten je Stimme">
                  {[1, 2, 3, 4].map((n) => (
                    <option key={n} value={n}>
                      {n} {n === 1 ? 'Variante' : 'Varianten'}
                    </option>
                  ))}
                </Select>
                <Button
                  size="sm"
                  variant="primary"
                  icon={<Wand2 className="size-3.5" aria-hidden />}
                  loading={design.isPending}
                  disabled={busy || !plan.designRoles.length}
                  onClick={() => design.mutate()}
                  data-testid="casting-design"
                >
                  Stimmen entwerfen ({plan.designRoles.length})
                </Button>
              </span>
            </div>
            <Checkbox checked={overwrite} onCheckedChange={setOverwrite} label="Bearbeitete Vorgaben ersetzen" className="text-sm" />
            {plan.briefRoles.length ? <AiTargetLine projectId={projectId} kind="voice_briefs" params={{ role_ids: plan.briefRoles, overwrite }} /> : null}
            {plan.designRoles.length < plan.briefRoles.length ? (
              <p className="text-xs text-subtle">
                Rollen mit Hörproben (Referenzstimme in der Rollenkarte), mit Standardstimme bzw. schon bestätigter Stimme werden beim Entwerfen übersprungen.
              </p>
            ) : null}
            {runningDesigns ? (
              <p className="text-xs text-info" data-testid="casting-designs-running">
                {runningDesigns === 1 ? 'Ein Stimmentwurf läuft' : `${runningDesigns} Stimmentwürfe laufen`} – die Varianten erscheinen unten in den Rollenkarten.
              </p>
            ) : null}
            {briefJob.latest && (isActive(briefJob.latest) || briefJob.latest.status === 'failed') ? <InlineJob job={briefJob.latest} /> : null}
            {[createRoles.error, rules.error, design.error, aiError, ignore.error].map((e, i) => (e ? <ErrorBox key={i} error={e} compact /> : null))}
            {ai.dialog}
          </div>
        ) : null}
      </div>
      {open.length ? (
        <ul className="divide-y divide-line border-t border-line" aria-label="Offene Besetzung" data-testid="casting-open">
          {open.map(row)}
        </ul>
      ) : null}
      {done.length ? (
        <details className="border-t border-line">
          <summary className="cursor-pointer px-4 py-2.5 text-sm font-medium text-muted hover:text-fg">Besetzt ({done.length})</summary>
          <ul className="divide-y divide-line border-t border-line">{done.map(row)}</ul>
        </details>
      ) : null}
      {hidden.length ? (
        <details className="border-t border-line">
          <summary className="cursor-pointer px-4 py-2.5 text-sm font-medium text-muted hover:text-fg">Ausgeblendet ({hidden.length})</summary>
          <ul className="divide-y divide-line border-t border-line">{hidden.map(row)}</ul>
        </details>
      ) : null}
    </section>
  )
}

