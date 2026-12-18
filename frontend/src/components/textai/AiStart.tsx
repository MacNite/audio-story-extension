/**
 * Start von Text-KI-Aufträgen mit Übertragungsvorschau.
 *
 * Ablauf: Plan vom Server holen (keine Netzwerkanfrage an Anbieter) → ist eine externe Übertragung nötig
 * und noch nicht freigegeben, zeigt der Dialog Ziel, Modell, Datenarten, Quellen, Umfang, Kosten und die
 * erste Anfrage. Erst „Nur diesen Auftrag freigeben“ bzw. „Für diese Aufgabe im Projekt merken“ erteilt
 * die Freigabe – gebunden an die serverseitig geprüfte Plan-ID. „Abbrechen“ erzeugt keinen Auftrag.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Cloud, HardDrive, ShieldAlert, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router'
import { errorMessage } from '../../api/client'
import {
  REMEDY_LABEL,
  costLabel,
  targetLabel,
  textaiApi,
  textaiKeys,
  type AiJobKind,
  type Plan,
  type PlanSubtask,
} from '../../api/textai'
import { qk } from '../../api/keys'
import type { Job, Me } from '../../api/types'
import { cn } from '../../lib/cn'
import { formatNumber } from '../../lib/format'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { ErrorBox, Notice } from '../ui/ErrorBox'
import { projectAiPath, taskLabel, usedSummaries } from './aiLogic'

// ----------------------------------------------------------------------------- Zielzeile vor dem Button
/** „Lokal · Ollama · qwen3:4b · lokal, keine API-Gebühr“ – je Teilaufgabe, ohne Anfrage an Anbieter. */
export function AiTargetLine({
  projectId,
  kind,
  params = {},
  className,
}: {
  projectId: string
  kind: AiJobKind
  params?: Record<string, unknown>
  className?: string
}) {
  const q = useQuery({
    queryKey: textaiKeys.estimate(projectId, kind, params),
    queryFn: () => textaiApi.plan(projectId, kind, params, false),
    staleTime: 20_000,
  })
  if (q.isPending) {
    return (
      <p className={cn('text-xs text-subtle', className)} data-testid="ai-target" data-state="loading">
        Text-KI-Ziel wird ermittelt …
      </p>
    )
  }
  if (q.error) {
    const e = errorMessage(q.error)
    return (
      <p className={cn('text-xs text-warning', className)} data-testid="ai-target" data-state="error">
        {e.message}
      </p>
    )
  }
  const plan = q.data
  return (
    <div className={cn('space-y-0.5 text-xs', className)} data-testid="ai-target" data-state={plan.usable ? 'ok' : 'blocked'}>
      {plan.subtasks.map((st) => (
        <SubtaskLine key={st.task} st={st} showLabel={plan.subtasks.length > 1} projectId={projectId} />
      ))}
    </div>
  )
}

function SubtaskLine({ st, showLabel, projectId }: { st: PlanSubtask; showLabel: boolean; projectId: string }) {
  const Icon = st.locality === 'external' ? Cloud : HardDrive
  return (
    <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-muted" data-testid="ai-target-line" data-task={st.task} data-locality={st.locality ?? 'none'}>
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {showLabel ? <span className="font-medium text-fg/90">{st.label}:</span> : null}
      <span className={cn(st.locality === 'external' && 'font-medium text-fg')}>{targetLabel(st)}</span>
      {st.usable && st.estimate ? <span>· {costLabel(st.estimate.cost)}</span> : null}
      {st.usable && st.consent_valid ? (
        <Badge tone="success" icon={<ShieldCheck className="size-3" aria-hidden />}>
          Freigabe gemerkt
        </Badge>
      ) : null}
      {!st.usable ? (
        <span className="text-warning">
          · {st.blocked_reason ?? 'Nicht verfügbar.'}{' '}
          {st.blocked_remedy || st.blocked_code ? (
            <Link to={projectAiPath(projectId)} className="font-medium underline">
              KI-Einstellungen
            </Link>
          ) : st.blocked_hint ? (
            <span className="text-muted">{st.blocked_hint}</span>
          ) : null}
        </span>
      ) : null}
    </p>
  )
}

// ----------------------------------------------------------------------------- Dialog
export function TransferPreviewDialog({
  plan,
  projectId,
  error,
  granting,
  onCancel,
  onGrant,
}: {
  plan: Plan
  projectId: string
  error: unknown
  granting: 'job' | 'task' | null
  onCancel: () => void
  onGrant: (scope: 'job' | 'task') => void
}) {
  const external = plan.subtasks.filter((s) => s.usable && s.locality === 'external')
  // Konten ohne Berechtigung „Externe Text-KI“ können nicht freigeben (der Server lehnt es ebenfalls ab)
  const me = useQueryClient().getQueryData<Me>(qk.me)
  const mayGrant = !me || me.allow_external_ai
  const blocked = !plan.usable
  const title = blocked ? 'Text-KI für diesen Auftrag nicht verfügbar' : 'Übertragung an externe Text-KI prüfen'
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onCancel()
      }}
      title={title}
      size="lg"
      testId="transfer-preview"
      description={
        blocked
          ? 'Es wurde kein Auftrag angelegt. Unten steht, was fehlt und wo du es änderst.'
          : 'Vor dem ersten Senden: Ziel, Modell, Datenarten, Umfang und Kosten. Ohne deine Freigabe wird nichts übertragen.'
      }
      footer={
        blocked ? (
          <>
            <Link to={projectAiPath(projectId)} className="inline-flex items-center gap-1 text-sm font-medium text-accent-text hover:underline">
              KI-Einstellungen des Projekts <ArrowUpRight className="size-3.5" aria-hidden />
            </Link>
            <Button variant="secondary" onClick={onCancel} data-testid="consent-cancel">
              Schließen
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onCancel} disabled={granting !== null} data-testid="consent-cancel">
              Abbrechen
            </Button>
            <Button
              variant="secondary"
              loading={granting === 'task'}
              disabled={granting !== null || !mayGrant}
              onClick={() => onGrant('task')}
              data-testid="consent-task"
            >
              Für diese Aufgabe im Projekt merken
            </Button>
            <Button
              variant="primary"
              loading={granting === 'job'}
              disabled={granting !== null || !mayGrant}
              onClick={() => onGrant('job')}
              data-testid="consent-job"
            >
              Nur diesen Auftrag freigeben
            </Button>
          </>
        )
      }
    >
      <div className="space-y-4">
        {error ? <ErrorBox error={error} compact /> : null}
        {!blocked && external.length && !mayGrant ? (
          <Notice tone="warning" icon={<ShieldAlert className="size-4" aria-hidden />} title="Freigabe für dein Konto nicht erlaubt">
            Übertragungen an externe Text-KI darf nur freigeben, wer die Berechtigung „Externe Text-KI“ hat. Ordne die Aufgabe in
            den KI-Einstellungen des Projekts einer lokalen Verbindung zu oder bitte die Administration um die Berechtigung.
          </Notice>
        ) : null}
        {plan.subtasks.map((st) => (
          <SubtaskPreview key={st.task} st={st} projectId={projectId} />
        ))}
        {!blocked && external.length ? (
          <Notice tone="info" icon={<ShieldAlert className="size-4" aria-hidden />} title="Was die Freigabe bedeutet">
            <ul className="list-disc space-y-0.5 pl-4">
              <li>
                „Nur diesen Auftrag freigeben“ gilt einmalig. „Für diese Aufgabe im Projekt merken“ gilt, bis sich Ziel,
                Modell, Quellenstand oder Datenumfang ändern.
              </li>
              <li>
                Widerruf jederzeit unter <strong>Projekt → KI-Einstellungen → Freigaben</strong>. Ein Widerruf stoppt weitere
                Anfragen; bereits übertragene Inhalte kann Hörwerk beim Anbieter nicht zurückholen.
              </li>
              <li>Audio, Stimmproben, Stimmprofile, Dateinamen, interne Pfade und Zugangsdaten werden nie übertragen.</li>
              <li>Ein erfolgreicher Verbindungstest ist keine Freigabe für Projektdaten.</li>
            </ul>
          </Notice>
        ) : null}
      </div>
    </Dialog>
  )
}

function SubtaskPreview({ st, projectId }: { st: PlanSubtask; projectId: string }) {
  const e = st.estimate
  const ext = st.locality === 'external'
  return (
    <section
      className={cn('rounded-xl border p-3', ext ? 'border-warning/40 bg-warning-soft/40' : 'border-line bg-surface-2')}
      data-testid="transfer-subtask"
      data-task={st.task}
      aria-label={st.label}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{st.label}</h3>
        <Badge tone={ext ? 'warning' : 'neutral'} icon={ext ? <Cloud className="size-3" aria-hidden /> : <HardDrive className="size-3" aria-hidden />}>
          {ext ? 'Extern' : 'Lokal'}
        </Badge>
        {st.consent_valid ? <Badge tone="success">Freigabe vorhanden</Badge> : null}
        {st.consent_required && !st.consent_valid ? <Badge tone="warning">Freigabe nötig</Badge> : null}
      </div>
      {!st.usable ? (
        <div className="mt-2">
          <ErrorBox message={st.blocked_reason ?? 'Nicht verfügbar.'} hint={st.blocked_hint ?? null} compact />
          {st.blocked_remedy && REMEDY_LABEL[st.blocked_remedy] ? (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted">
              <span>Abhilfe: {REMEDY_LABEL[st.blocked_remedy]}</span>
              <RemedyActions remedy={st.blocked_remedy} projectId={projectId} />
            </div>
          ) : null}
        </div>
      ) : (
        <dl className="mt-2 grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[10rem_1fr]">
          <dt className="text-muted">Ziel</dt>
          <dd data-testid="transfer-target">
            {st.profile_name} ({st.kind_label}) · <span className="font-mono text-xs">{st.target ?? '–'}</span>
          </dd>
          <dt className="text-muted">Modell</dt>
          <dd className="font-mono text-xs">{st.model ?? '–'}</dd>
          <dt className="text-muted">Datenarten</dt>
          <dd>{st.categories.map((c) => c.label).join(', ') || '–'}</dd>
          {e?.sources?.length ? (
            <>
              <dt className="text-muted">Quellen</dt>
              <dd>
                {e.sources.map((s) => (
                  <span key={s.ref} className="mr-2 inline-block">
                    <span className="font-mono text-xs">{s.ref}</span> {s.name ? <span className="text-muted">({s.name}, nur lokal angezeigt)</span> : null}
                  </span>
                ))}
              </dd>
            </>
          ) : null}
          {e ? (
            <>
              <dt className="text-muted">Umfang</dt>
              <dd>
                {formatNumber(e.requests)} Anfrage(n), ca. {formatNumber(e.input_tokens)} Eingabe- und bis {formatNumber(e.output_tokens)} Ausgabe-Tokens
                {e.max_requests && e.max_requests > e.requests ? ` (höchstens ${formatNumber(e.max_requests)} Anfragen mit Korrekturen)` : ''}
              </dd>
              <dt className="text-muted">Kosten</dt>
              <dd data-testid="transfer-cost">
                {costLabel(e.cost)}
                {e.cost.price_source ? (
                  <span className="block text-xs text-subtle">
                    Preisliste: {e.cost.price_source}, Stand {e.cost.price_as_of}. API-Schätzung, keine Rechnung.
                  </span>
                ) : null}
              </dd>
            </>
          ) : null}
          {st.fallback ? (
            <>
              <dt className="text-muted">Lokaler Ersatz</dt>
              <dd>
                {st.fallback.profile_name} · {st.fallback.model} (nur bei Ausfall des externen Ziels)
              </dd>
            </>
          ) : null}
        </dl>
      )}
      {st.usable && e ? (
        <>
          {e.note ? <p className="mt-2 text-xs text-muted">{e.note}</p> : null}
          {e.rules?.length ? (
            <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs text-muted">
              {e.rules.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          ) : null}
          {e.preview ? (
            <details className="mt-2 rounded-lg border border-line bg-surface-1">
              <summary className="cursor-pointer px-3 py-2 text-sm font-medium">Textvorschau der ersten Anfrage anzeigen</summary>
              <pre className="hw-scroll max-h-72 overflow-auto px-3 pb-3 text-xs whitespace-pre-wrap" data-testid="transfer-preview-text">
                {e.preview}
              </pre>
            </details>
          ) : null}
        </>
      ) : null}
    </section>
  )
}

// ----------------------------------------------------------------------------- Ergebnis und Abhilfe
export function UsedTargets({ job, className }: { job: Job; className?: string }) {
  const items = usedSummaries(job)
  if (!items.length) return null
  return (
    <ul className={cn('space-y-0.5 text-xs text-muted', className)} data-testid="ai-used">
      {items.map((s) => (
        <li key={s.task}>
          <span className="font-medium text-fg/90">{taskLabel(s.task)}:</span>{' '}
          {s.used ? `verwendet ${targetLabel({ ...s.used, kind_label: s.used.kind })}` : 'nicht ausgeführt (Ergebnis wiederverwendet)'}
          {s.fallback ? <span className="text-warning"> · lokaler Ersatz statt {s.fallback.from}</span> : null}
        </li>
      ))}
    </ul>
  )
}

/** Konkrete Abhilfe für Text-KI-Fehler (Schlüssel ersetzen, Modell wechseln, Lokal fortsetzen …). */
export function RemedyActions({
  remedy,
  projectId,
  onReview,
  className,
}: {
  remedy: string | null | undefined
  projectId: string | null
  onReview?: () => void
  className?: string
}) {
  if (!remedy || !REMEDY_LABEL[remedy]) return null
  const label = REMEDY_LABEL[remedy]
  const cls = 'inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface-1 px-2.5 py-1 text-xs font-medium hover:bg-surface-3'
  let target: string | null = null
  if (remedy === 'schluessel_ersetzen' || remedy === 'verbindung_pruefen') target = '/einrichtung#ki-anbieter'
  else if (remedy === 'verbrauch_klaeren') target = '/einrichtung#ki-verbrauch'
  else if (projectId && ['modell_wechseln', 'lokal_fortsetzen', 'budget_pruefen', 'datenumfang_pruefen'].includes(remedy))
    target = projectAiPath(projectId)
  if (remedy === 'freigabe_pruefen' && onReview) {
    return (
      <div className={className}>
        <button type="button" className={cls} onClick={onReview} data-testid="remedy-action" data-remedy={remedy}>
          {label}
        </button>
      </div>
    )
  }
  if (!target) return null
  return (
    <div className={className}>
      <Link to={target} className={cls} data-testid="remedy-action" data-remedy={remedy}>
        {label} <ArrowUpRight className="size-3" aria-hidden />
      </Link>
    </div>
  )
}
