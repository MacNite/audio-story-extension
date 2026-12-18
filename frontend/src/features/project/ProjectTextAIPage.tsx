/**
 * Projekt → KI-Einstellungen.
 *
 * Erbt die globale Zuordnung; einzelne Werte lassen sich überschreiben und auf Vererbung zurücksetzen.
 * Datenumfang (was das Projekt verlassen darf), Kostenlimit, Freigaben (mit Widerruf) und die
 * Freigabefassung der Serienbibel. Die globale Betriebsart „Nur lokal“ kann ein Projekt nicht aufheben.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, Cloud, HardDrive, Plus, RotateCcw, Save, ShieldCheck, ShieldOff, Trash2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { Link, useParams } from 'react-router'
import { projectApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { useMe } from '../auth/RequireAuth'
import {
  ORIGIN_LABEL,
  targetLabel,
  textaiApi,
  textaiKeys,
  type ConsentInfo,
  type DataScope,
  type Overview,
  type ProjectTask,
  type ProjectTextAI,
  type ReleaseBible,
} from '../../api/textai'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Field, Input, Select, Textarea } from '../../components/ui/Field'
import { PageSpinner } from '../../components/ui/Spinner'
import { useToast } from '../../components/ui/Toast'
import { cn } from '../../lib/cn'
import { formatRelative } from '../../lib/format'
import { LEVEL_LABEL, profileOptionLabel } from '../setup/textaiLabels'
import { UnclearEntries, UsageTable } from '../setup/UsageSection'

const SCOPE_HELP: Record<DataScope, string> = {
  local_only: 'Nichts verlässt den Server. Externe Text-KI ist für dieses Projekt gesperrt.',
  summaries:
    'Nur geprüfte Kapitelnotizen bzw. die Freigabefassung der Serienbibel, Rollennamen und Schreibvorgaben. Keine Transkripte, keine Belegzitate, keine Dateinamen.',
  excerpts:
    'Zusätzlich kurze, genehmigte Ausschnitte aus freigegebenen Transkripten (z. B. für Rollen und Kapitelanalyse). Nur aus Quellen mit Textrechten.',
}

function useInvalidate(pid: string) {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: ['p', pid] })
    void qc.invalidateQueries({ queryKey: ['textai'] })
  }
}

// ----------------------------------------------------------------------------- Datenumfang und Limit
function PolicyCard({ pid, data }: { pid: string; data: ProjectTextAI }) {
  const toast = useToast()
  const invalidate = useInvalidate(pid)
  const name = useId()
  const [limit, setLimit] = useState(data.policy.budget_limit ?? '')
  const [currency, setCurrency] = useState(data.policy.budget_currency ?? 'USD')
  const scope = useMutation({
    mutationFn: (s: DataScope) => textaiApi.putPolicy(pid, { data_scope: s }),
    onSuccess: () => {
      toast.success('Datenumfang gespeichert', 'Erweiterte Datenarten brauchen eine neue Freigabe.')
      invalidate()
    },
  })
  const budget = useMutation({
    mutationFn: (clear: boolean) =>
      textaiApi.putPolicy(pid, clear ? { clear_budget: true } : { budget_limit: limit.trim(), budget_currency: currency.trim().toUpperCase() }),
    onSuccess: () => {
      toast.success('Kostenlimit gespeichert')
      invalidate()
    },
  })
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="ki-daten-title" data-testid="project-policy">
      <h2 id="ki-daten-title" className="font-display text-xl font-semibold">
        Datenumfang und Kostenlimit
      </h2>
      <fieldset className="space-y-2" data-testid="data-scope">
        <legend className="hw-label">Was dieses Projekt an externe Text-KI übertragen darf</legend>
        {(['local_only', 'summaries', 'excerpts'] as DataScope[]).map((s) => (
          <label
            key={s}
            className={cn(
              'flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 focus-within:outline-2 focus-within:outline-focus',
              data.policy.data_scope === s ? 'border-accent bg-accent-soft/60' : 'border-line bg-surface-2',
            )}
          >
            <input
              type="radio"
              name={name}
              className="mt-1 size-4"
              checked={data.policy.data_scope === s}
              disabled={scope.isPending}
              onChange={() => scope.mutate(s)}
              data-testid={`scope-${s}`}
            />
            <span>
              <span className="font-semibold">{s === 'local_only' ? 'Nur lokal' : s === 'summaries' ? 'Nur geprüfte Zusammenfassungen und Schreibvorgaben' : 'Auch genehmigte Transkriptausschnitte'}</span>
              <span className="block text-xs text-muted">{SCOPE_HELP[s]}</span>
            </span>
          </label>
        ))}
        {scope.error ? <ErrorBox error={scope.error} compact /> : null}
      </fieldset>
      <div className="space-y-2">
        <p className="hw-label">Hartes Kostenlimit (optional)</p>
        <p className="text-xs text-muted">
          Vor jeder kostenpflichtigen Anfrage wird der Höchstbetrag reserviert und danach abgerechnet. Ohne hinterlegten Preis wird bei
          aktivem Limit nicht gesendet. Bisher verbraucht:{' '}
          <span className="font-medium text-fg">{data.policy.budget_used !== null ? `${data.policy.budget_used} ${data.policy.budget_currency}` : '–'}</span>
        </p>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (limit.trim()) budget.mutate(false)
          }}
        >
          <Field label="Betrag" className="w-40">
            {({ id }) => <Input id={id} inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} placeholder="z. B. 5.00" data-testid="budget-limit" />}
          </Field>
          <Field label="Währung" className="w-28">
            {({ id }) => <Input id={id} maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} data-testid="budget-currency" />}
          </Field>
          <Button type="submit" variant="secondary" icon={<Save className="size-4" aria-hidden />} disabled={!limit.trim()} loading={budget.isPending && budget.variables === false}>
            Limit speichern
          </Button>
          {data.policy.budget_limit !== null ? (
            <Button type="button" variant="ghost" loading={budget.isPending && budget.variables === true} onClick={() => budget.mutate(true)}>
              Limit entfernen
            </Button>
          ) : null}
        </form>
        {budget.error ? <ErrorBox error={budget.error} compact /> : null}
      </div>
    </section>
  )
}

// ----------------------------------------------------------------------------- Aufgaben
function TaskOverride({ pid, t, ov, last }: { pid: string; t: ProjectTask; ov: Overview | undefined; last: ProjectTextAI['last_used'][string] | undefined }) {
  const toast = useToast()
  const invalidate = useInvalidate(pid)
  const [profile, setProfile] = useState(t.project.profile_id ?? '')
  const [model, setModel] = useState(t.project.model ?? '')
  const [fb, setFb] = useState<'inherit' | 'on' | 'off'>(t.project.fallback_enabled === null ? 'inherit' : t.project.fallback_enabled ? 'on' : 'off')
  const [fbProfile, setFbProfile] = useState(t.project.fallback_profile_id ?? '')
  const [fbModel, setFbModel] = useState(t.project.fallback_model ?? '')
  const locals = (ov?.profiles ?? []).filter((p) => p.locality === 'local')
  const dirty =
    profile !== (t.project.profile_id ?? '') ||
    model !== (t.project.model ?? '') ||
    fb !== (t.project.fallback_enabled === null ? 'inherit' : t.project.fallback_enabled ? 'on' : 'off') ||
    fbProfile !== (t.project.fallback_profile_id ?? '') ||
    fbModel !== (t.project.fallback_model ?? '')
  const save = useMutation({
    mutationFn: () =>
      textaiApi.putProjectTask(pid, t.task, {
        profile_id: profile || null,
        model: model.trim() || null,
        fallback_enabled: fb === 'inherit' ? null : fb === 'on',
        fallback_profile_id: fb === 'on' ? fbProfile || locals[0]?.id || null : null,
        fallback_model: fb === 'on' ? fbModel.trim() || null : null,
      }),
    onSuccess: () => {
      toast.success('Projekt-Einstellung gespeichert', `${t.label}: bisherige Ergebnisse bleiben erhalten.`)
      invalidate()
    },
  })
  const reset = useMutation({
    mutationFn: () => textaiApi.putProjectTask(pid, t.task, { reset: true }),
    onSuccess: () => {
      toast.success('Auf Vererbung zurückgesetzt', t.label)
      invalidate()
    },
  })
  const overridden = Object.values(t.project).some((v) => v !== null)
  const inheritedLabel = targetLabel({ locality: t.inherited.locality, profile_name: t.inherited.profile_name, model: t.inherited.model })
  return (
    <article className="space-y-3 rounded-xl border border-line bg-surface-2 p-4" aria-label={t.label} data-testid="project-task" data-task={t.task}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-1 font-semibold">{t.label}</h3>
        <Badge tone={t.locality === 'external' ? 'warning' : 'neutral'} icon={t.locality === 'external' ? <Cloud className="size-3" aria-hidden /> : <HardDrive className="size-3" aria-hidden />}>
          {targetLabel(t)}
        </Badge>
        <Badge tone="neutral" wrap>
          Herkunft: {ORIGIN_LABEL[t.origin] ?? t.origin}
          {t.model_origin && t.model_origin !== t.origin ? ` · Modell: ${ORIGIN_LABEL[t.model_origin] ?? t.model_origin}` : ''}
        </Badge>
        {t.usable ? null : <Badge tone="danger" wrap>{t.blocked_reason ?? 'Nicht verfügbar'}</Badge>}
      </div>
      <p className="text-xs text-muted">
        Geerbt (global): {inheritedLabel} · Benötigter Datenumfang: {LEVEL_LABEL[t.level]}
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Verbindung im Projekt">
          {({ id }) => (
            <Select id={id} value={profile} onChange={(e) => setProfile(e.target.value)} data-testid="project-task-profile">
              <option value="">Erben ({t.inherited.profile_name ?? 'keine'})</option>
              {(ov?.profiles ?? []).map((p) => (
                <option key={p.id} value={p.id} disabled={ov?.mode === 'local' && p.locality === 'external'}>
                  {profileOptionLabel(p)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Modell im Projekt">
          {({ id }) => <Input id={id} value={model} placeholder={`Erben (${t.inherited.model ?? 'Standardmodell'})`} onChange={(e) => setModel(e.target.value)} data-testid="project-task-model" />}
        </Field>
        <Field label="Lokaler Ersatz">
          {({ id }) => (
            <Select id={id} value={fb} onChange={(e) => setFb(e.target.value as typeof fb)}>
              <option value="inherit">Erben ({t.fallback_enabled ? 'an' : 'aus'})</option>
              <option value="on" disabled={!locals.length}>
                An – nur bei Ausfall, nur lokal
              </option>
              <option value="off">Aus</option>
            </Select>
          )}
        </Field>
        {fb === 'on' ? (
          <div className="grid grid-cols-2 gap-2">
            <Field label="Ersatzverbindung">
              {({ id }) => (
                <Select id={id} value={fbProfile || locals[0]?.id || ''} onChange={(e) => setFbProfile(e.target.value)}>
                  {locals.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Ersatzmodell">{({ id }) => <Input id={id} value={fbModel} onChange={(e) => setFbModel(e.target.value)} placeholder="lokales Modell" />}</Field>
          </div>
        ) : null}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant={dirty ? 'primary' : 'secondary'} disabled={!dirty} loading={save.isPending} icon={<Save className="size-3.5" aria-hidden />} onClick={() => save.mutate()} data-testid="project-task-save">
          Speichern
        </Button>
        {overridden ? (
          <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" aria-hidden />} loading={reset.isPending} onClick={() => reset.mutate()} data-testid="project-task-reset">
            Auf Vererbung zurücksetzen
          </Button>
        ) : null}
      </div>
      {save.error ? <ErrorBox error={save.error} compact /> : null}
      {reset.error ? <ErrorBox error={reset.error} compact /> : null}
      <div className="border-t border-line pt-2 text-xs text-muted" data-testid="project-task-last">
        <span className="font-medium text-fg/90">Zuletzt verwendet:</span>{' '}
        {last?.used ? (
          <>
            {targetLabel({ ...last.used, kind_label: last.used.kind })} ({formatRelative(last.finished_at ?? null)})
            {last.fallback ? <span className="text-warning"> · lokaler Ersatz statt {last.fallback.from}</span> : null}
          </>
        ) : last ? (
          'Ergebnis wiederverwendet (keine neue Anfrage)'
        ) : (
          'noch nicht ausgeführt'
        )}
        <span className="block">Änderungen wirken erst beim nächsten bewusst gestarteten Auftrag; vorhandene Ergebnisse bleiben.</span>
      </div>
    </article>
  )
}

// ----------------------------------------------------------------------------- Freigaben
function ConsentList({ pid, consents }: { pid: string; consents: ConsentInfo[] }) {
  const toast = useToast()
  const invalidate = useInvalidate(pid)
  const [all, setAll] = useState(false)
  const revoke = useMutation({
    mutationFn: (id: string) => textaiApi.revoke(pid, id),
    onSuccess: (r) => {
      toast.success('Freigabe widerrufen', r.note)
      invalidate()
    },
  })
  const active = consents.filter((c) => !c.revoked_at && (c.scope === 'task' || !c.job_id))
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="ki-freigaben-title" data-testid="consents">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="ki-freigaben-title" className="flex flex-1 items-center gap-2 font-display text-xl font-semibold">
          <ShieldCheck className="size-5 text-accent-text" aria-hidden /> Freigaben
        </h2>
        {active.length ? (
          <Button variant="danger" size="sm" icon={<ShieldOff className="size-3.5" aria-hidden />} onClick={() => setAll(true)} data-testid="revoke-all">
            Alle widerrufen
          </Button>
        ) : null}
      </div>
      <p className="text-sm text-muted">
        Eine Freigabe gilt nur für das geprüfte Ziel, Modell, den Quellenstand und den Datenumfang. Ein Widerruf stoppt weitere Anfragen sofort
        – auch laufender Aufträge. Bereits übertragene Inhalte kann Hörwerk beim Anbieter nicht zurückholen. Eine Stimmeinwilligung ist keine
        Cloud-Freigabe.
      </p>
      {consents.length ? (
        <ul className="divide-y divide-line rounded-xl border border-line">
          {consents.map((c) => {
            const isActive = !c.revoked_at && (c.scope === 'task' || !c.job_id)
            return (
              <li key={c.id} className="flex flex-wrap items-center gap-2 px-3 py-2.5 text-sm" data-testid="consent-row" data-scope={c.scope} data-active={isActive}>
                <span className="min-w-0 flex-1">
                  <span className="font-medium">{c.task_label}</span> · {c.profile_name} · <span className="font-mono text-xs">{c.model}</span>
                  <span className="block text-xs text-muted">
                    {c.scope === 'task' ? 'Für die Aufgabe im Projekt gemerkt' : c.job_id ? 'Einmalig (verbraucht)' : 'Einmalig'} · {formatRelative(c.created_at)} ·{' '}
                    {c.categories.join(', ')}
                    {!c.valid_profile ? ' · Verbindung seitdem geändert (gilt nicht mehr)' : ''}
                  </span>
                </span>
                {c.revoked_at ? <Badge tone="neutral">Widerrufen</Badge> : null}
                {isActive ? (
                  <Button size="sm" variant="ghost" icon={<Trash2 className="size-3.5" aria-hidden />} loading={revoke.isPending && revoke.variables === c.id} onClick={() => revoke.mutate(c.id)} data-testid="consent-revoke">
                    Widerrufen
                  </Button>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="text-sm text-muted">Noch keine Freigaben – bisher wurden keine Projektdaten an externe Text-KI übertragen.</p>
      )}
      {revoke.error ? <ErrorBox error={revoke.error} compact /> : null}
      <ConfirmDialog
        open={all}
        onOpenChange={setAll}
        title="Alle Freigaben widerrufen?"
        confirmLabel="Alle widerrufen"
        danger
        onConfirm={async () => {
          await textaiApi.revokeAll(pid)
          toast.success('Alle Freigaben widerrufen')
          invalidate()
        }}
        testId="revoke-all-dialog"
      >
        Weitere externe Anfragen dieses Projekts werden gestoppt, bis du erneut freigibst. Bereits übertragene Inhalte bleiben beim Anbieter.
      </ConfirmDialog>
    </section>
  )
}

// ----------------------------------------------------------------------------- Freigabefassung
type ListKey = 'characters' | 'relationships' | 'events' | 'open_threads'
const LIST_FIELDS: Record<ListKey, { label: string; fields: { key: string; label: string; wide?: boolean }[] }> = {
  characters: { label: 'Figuren', fields: [{ key: 'name', label: 'Name' }, { key: 'description', label: 'Beschreibung', wide: true }] },
  relationships: { label: 'Beziehungen', fields: [{ key: 'a', label: 'Figur A' }, { key: 'b', label: 'Figur B' }, { key: 'relation', label: 'Beziehung', wide: true }] },
  events: { label: 'Ereignisse', fields: [{ key: 'description', label: 'Beschreibung', wide: true }, { key: 'source_ref', label: 'Bezug (neutral)' }] },
  open_threads: { label: 'Offene Fäden', fields: [{ key: 'description', label: 'Beschreibung', wide: true }, { key: 'source_ref', label: 'Bezug (neutral)' }] },
}

type Row = Record<string, string>

function ReleaseBibleEditor({ pid, rb }: { pid: string; rb: ReleaseBible }) {
  const toast = useToast()
  const invalidate = useInvalidate(pid)
  const [content, setContent] = useState<Record<string, unknown>>(rb.content)
  const [open, setOpen] = useState(false)
  const save = useMutation({
    mutationFn: () => textaiApi.saveReleaseBible(pid, content),
    onSuccess: () => {
      toast.success('Freigabefassung gespeichert', 'Die lokale Serienbibel bleibt unverändert.')
      invalidate()
    },
  })
  const reset = useMutation({
    mutationFn: () => textaiApi.resetReleaseBible(pid),
    onSuccess: () => {
      toast.success('Freigabefassung zurückgesetzt', 'Sie wird wieder aus der Serienbibel abgeleitet.')
      invalidate()
    },
  })
  const text = (k: string) => String(content[k] ?? '')
  const rows = (k: ListKey) => (Array.isArray(content[k]) ? (content[k] as Row[]) : [])
  const setRows = (k: ListKey, r: Row[]) => setContent({ ...content, [k]: r })
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="ki-freigabefassung-title" data-testid="release-bible">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="ki-freigabefassung-title" className="flex-1 font-display text-xl font-semibold">
          Freigabefassung der Serienbibel
        </h2>
        {rb.edited ? <Badge tone="info">Bearbeitet</Badge> : <Badge tone="neutral">Abgeleitet</Badge>}
        {rb.stale ? <Badge tone="warning">Serienbibel seitdem geändert</Badge> : null}
        {rb.needs_review ? <Badge tone="danger">Prüfung nötig (Herkunft unbekannt)</Badge> : null}
      </div>
      <p className="text-sm text-muted">
        Diese Fassung – nicht die lokale Serienbibel mit Belegzitaten – geht bei „Nur geprüfte Zusammenfassungen“ an externe Text-KI. Belegzitate
        und Quellnamen sind entfernt; Bezüge nutzen neutrale Kennungen (Q1-K2).
      </p>
      {!open ? (
        <Button variant="secondary" onClick={() => setOpen(true)} data-testid="release-bible-open">
          Prüfen und bearbeiten
        </Button>
      ) : (
        <div className="space-y-4">
          {(['premise', 'setting', 'tone'] as const).map((k) => (
            <Field key={k} label={k === 'premise' ? 'Prämisse' : k === 'setting' ? 'Schauplatz' : 'Ton'}>
              {({ id }) => <Textarea id={id} value={text(k)} onChange={(e) => setContent({ ...content, [k]: e.target.value })} className="min-h-[4rem]" />}
            </Field>
          ))}
          {(Object.keys(LIST_FIELDS) as ListKey[]).map((k) => (
            <fieldset key={k} className="space-y-2">
              <legend className="hw-label">{LIST_FIELDS[k].label}</legend>
              {rows(k).map((r, i) => (
                <div key={i} className="flex flex-wrap items-end gap-2">
                  {LIST_FIELDS[k].fields.map((f) => (
                    <Input
                      key={f.key}
                      aria-label={`${LIST_FIELDS[k].label} ${i + 1}: ${f.label}`}
                      placeholder={f.label}
                      className={f.wide ? 'min-w-[14rem] flex-[2]' : 'min-w-[8rem] flex-1'}
                      value={r[f.key] ?? ''}
                      onChange={(e) => setRows(k, rows(k).map((x, j) => (j === i ? { ...x, [f.key]: e.target.value } : x)))}
                    />
                  ))}
                  <Button size="sm" variant="ghost" aria-label={`${LIST_FIELDS[k].label} ${i + 1} entfernen`} icon={<Trash2 className="size-3.5" aria-hidden />} onClick={() => setRows(k, rows(k).filter((_, j) => j !== i))} />
                </div>
              ))}
              <Button
                size="sm"
                variant="ghost"
                icon={<Plus className="size-3.5" aria-hidden />}
                onClick={() => setRows(k, [...rows(k), Object.fromEntries(LIST_FIELDS[k].fields.map((f) => [f.key, '']))])}
              >
                Eintrag hinzufügen
              </Button>
            </fieldset>
          ))}
          <div className="flex flex-wrap gap-2">
            <Button icon={<Save className="size-4" aria-hidden />} loading={save.isPending} onClick={() => save.mutate()} data-testid="release-bible-save">
              Geprüft speichern
            </Button>
            {rb.edited ? (
              <Button variant="ghost" icon={<RotateCcw className="size-4" aria-hidden />} loading={reset.isPending} onClick={() => reset.mutate()}>
                Aus Serienbibel neu ableiten
              </Button>
            ) : null}
          </div>
          {save.error ? <ErrorBox error={save.error} compact /> : null}
          {reset.error ? <ErrorBox error={reset.error} compact /> : null}
        </div>
      )}
    </section>
  )
}

// ----------------------------------------------------------------------------- Seite
export default function ProjectTextAIPage() {
  const { projectId = '' } = useParams()
  const project = useQuery({ queryKey: qk.project(projectId), queryFn: () => projectApi.get(projectId) })
  const data = useQuery({ queryKey: textaiKeys.project(projectId), queryFn: () => textaiApi.project(projectId) })
  const ov = useQuery({ queryKey: textaiKeys.overview, queryFn: textaiApi.overview })
  const usage = useQuery({ queryKey: textaiKeys.usage(projectId), queryFn: () => textaiApi.usage(projectId) })
  const me = useMe()
  // Datenumfang, Budget und Aufgaben-Überschreibungen: nur Eigentümer und Administration
  const canManage = !!project.data?.can_manage
  const isAdmin = !!me.data?.is_admin
  useEffect(() => {
    document.title = `KI-Einstellungen · ${project.data?.title ?? ''} – Hörwerk Studio`
    return () => {
      document.title = 'Hörwerk Studio'
    }
  }, [project.data])
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-8 md:px-8" data-testid="project-textai">
      <header className="space-y-1">
        <Link to={`/projekte/${encodeURIComponent(projectId)}`} className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg">
          <ChevronLeft className="size-3.5" aria-hidden /> Zurück zum Projekt
        </Link>
        <p className="hw-eyebrow">{project.data?.title ?? 'Projekt'}</p>
        <h1 className="font-display text-3xl font-semibold">KI-Einstellungen</h1>
        <p className="max-w-3xl text-sm text-muted">
          Das Projekt erbt die globale Aufgabenzuordnung. Hier kannst du einzelne Werte überschreiben, den Datenumfang festlegen und Freigaben
          verwalten. Audio, Stimmproben und Stimmprofile werden nie an Text-KI übertragen.
        </p>
      </header>
      {data.isPending ? <PageSpinner /> : null}
      {data.error ? <ErrorBox error={data.error} onRetry={() => void data.refetch()} /> : null}
      {data.data ? (
        <>
          {data.data.mode === 'local' ? (
            <Notice tone="info" title="Betriebsart „Nur lokal“ (global)">
              Externe Text-KI ist systemweit gesperrt – auch für dieses Projekt. Ändern lässt sich das nur unter{' '}
              <Link to="/einrichtung#ki-anbieter" className="font-medium underline">
                Einrichtung → KI-Anbieter
              </Link>
              .
            </Notice>
          ) : null}
          {project.data && !canManage ? (
            <Notice tone="info" title="Nur ansehen">
              Datenumfang, Budget und Aufgabenzuordnung dieses Projekts ändert nur, wem es gehört
              {project.data.owner ? ` (${project.data.owner.username})` : ''}, oder die Administration.
            </Notice>
          ) : null}
          <fieldset disabled={!canManage} className="contents">
            <PolicyCard key={`${data.data.policy.budget_limit}|${data.data.policy.budget_currency}`} pid={projectId} data={data.data} />
          </fieldset>
          <fieldset disabled={!canManage} className="contents">
          <section className="hw-card space-y-4 p-5" aria-labelledby="ki-aufgaben-projekt-title" data-testid="project-tasks">
            <h2 id="ki-aufgaben-projekt-title" className="font-display text-xl font-semibold">
              Aufgaben
            </h2>
            <div className="space-y-3">
              {data.data.tasks.map((t) => (
                <TaskOverride
                  key={`${t.task}|${JSON.stringify(t.project)}`}
                  pid={projectId}
                  t={t}
                  ov={ov.data}
                  last={data.data.last_used[t.task]}
                />
              ))}
            </div>
          </section>
          </fieldset>
          <ConsentList pid={projectId} consents={data.data.consents} />
          {data.data.release_bible ? <ReleaseBibleEditor key={`${data.data.release_bible.basis_version}|${data.data.release_bible.edited}`} pid={projectId} rb={data.data.release_bible} /> : null}
          <section className="hw-card space-y-4 p-5" aria-labelledby="ki-verbrauch-projekt-title" data-testid="project-usage">
            <h2 id="ki-verbrauch-projekt-title" className="font-display text-xl font-semibold">
              Verbrauch dieses Projekts
            </h2>
            <p className="text-sm text-muted">{usage.data?.note}</p>
            {usage.data ? (
              <>
                <fieldset disabled={!isAdmin} className="contents">
                  <UnclearEntries entries={usage.data.entries} />
                </fieldset>
                <UsageTable summary={usage.data.summary} projectNames={{ [projectId]: project.data?.title ?? 'Projekt' }} />
              </>
            ) : null}
          </section>
          {Object.keys(data.data.refs).length ? (
            <details className="rounded-xl border border-line bg-surface-2 text-sm">
              <summary className="cursor-pointer px-4 py-2.5 font-medium">Neutrale Quellkennungen</summary>
              <ul className="space-y-0.5 px-4 pb-3">
                {Object.entries(data.data.refs).map(([ref, name]) => (
                  <li key={ref}>
                    <span className="font-mono text-xs">{ref}</span> = {name} <span className="text-xs text-muted">(Name bleibt lokal)</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : null}
    </div>
  )
}
