/**
 * Einrichtung → KI-Anbieter: Betriebsart, gespeicherte Verbindungen, Schlüssel, Tests und Modelle.
 *
 * Seitenaufrufe und Statusaktualisierungen kontaktieren keine Anbieter. Netzwerk nur nach ausdrücklicher
 * Aktion (Verbindung testen, Modelle abrufen, Schema-Test, Modell herunterladen). Gespeicherte Schlüssel
 * kommen nie zum Browser zurück; Eingabefelder werden nach dem Senden geleert.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Ban,
  CheckCircle2,
  Cloud,
  Download,
  FlaskConical,
  HardDrive,
  KeyRound,
  ListChecks,
  Pencil,
  PlugZap,
  Plus,
  Power,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { errorMessage } from '../../api/client'
import { qk } from '../../api/keys'
import {
  KEY_STATE_LABEL,
  textaiApi,
  textaiKeys,
  type Affected,
  type CheckResult,
  type KindInfo,
  type Overview,
  type Profile,
  type ProviderKind,
  type SchemaTestInfo,
  type SchemaTestResult,
  type TextAIMode,
} from '../../api/textai'
import type { Job } from '../../api/types'
import { InlineJob } from '../../components/jobs/JobCard'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Dialog } from '../../components/ui/Dialog'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../components/ui/Field'
import { useToast } from '../../components/ui/Toast'
import { isActive, upsertJob } from '../../hooks/useJobs'
import { cn } from '../../lib/cn'
import { formatNumber, formatRelative } from '../../lib/format'

const MODE_HELP: Record<TextAIMode, string> = {
  local:
    'Keine Verbindung zu externen KI-Diensten – auch keine Modelllisten, Verbindungstests oder Hintergrundprüfungen. Ollama-Cloud-Modelle sind gesperrt.',
  hybrid:
    'Lokale und externe Verbindungen, je Aufgabe festgelegt. Projektdaten gehen erst nach Übertragungsvorschau und Freigabe hinaus.',
  external:
    'Alle Text-Aufgaben dürfen extern laufen; Ollama ist dann nicht nötig. Audio (Transkription, Sprecher, Stimmen) bleibt immer lokal.',
}

function useInvalidate() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: ['textai'] })
    void qc.invalidateQueries({ queryKey: ['p'] })
  }
}

// ----------------------------------------------------------------------------- Betriebsart
function ModeChooser({ ov }: { ov: Overview }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const name = useId()
  const set = useMutation({
    mutationFn: (m: TextAIMode) => textaiApi.setMode(m),
    onSuccess: (r) => {
      toast.success('Betriebsart gespeichert', ov.modes.find((m) => m.id === r.mode)?.label)
      invalidate()
    },
  })
  return (
    <fieldset className="space-y-2" data-testid="textai-mode">
      <legend className="hw-label">Betriebsart der Text-KI</legend>
      <div className="grid gap-2 md:grid-cols-3">
        {ov.modes.map((m) => {
          const active = ov.mode === m.id
          return (
            <label
              key={m.id}
              className={cn(
                'flex cursor-pointer flex-col gap-1 rounded-xl border p-3 focus-within:outline-2 focus-within:outline-focus',
                active ? 'border-accent bg-accent-soft/60' : 'border-line bg-surface-2 hover:border-line-strong',
              )}
            >
              <span className="flex items-center gap-2 font-semibold">
                <input
                  type="radio"
                  name={name}
                  value={m.id}
                  checked={active}
                  disabled={set.isPending}
                  onChange={() => set.mutate(m.id)}
                  className="size-4 accent-[var(--color-accent)]"
                  data-testid={`mode-${m.id}`}
                />
                {m.label}
              </span>
              <span className="text-xs text-muted">{MODE_HELP[m.id]}</span>
            </label>
          )
        })}
      </div>
      {set.error ? <ErrorBox error={set.error} compact /> : null}
    </fieldset>
  )
}

// ----------------------------------------------------------------------------- Hilfen
function kindInfo(ov: Overview, kind: ProviderKind): KindInfo | undefined {
  return ov.kinds.find((k) => k.kind === kind)
}

function keySourceLabel(p: Profile): string {
  if (p.key.source === 'slot') return `Secret-Datei/Umgebungsvariable „${p.key.slot}“`
  if (p.key.source === 'stored') return 'Im Web-UI eingegeben, verschlüsselt gespeichert'
  return p.key.required ? 'Noch keiner' : 'Keiner (optional)'
}

function externalBlocked(ov: Overview, p: Profile): boolean {
  return ov.mode === 'local' && p.locality === 'external'
}

// ----------------------------------------------------------------------------- Abschnitt
export function TextAIProviders({ ov, jobs }: { ov: Overview; jobs: Job[] }) {
  const [adding, setAdding] = useState(false)
  return (
    <section className="hw-card space-y-5 p-5" aria-labelledby="ki-anbieter-title" data-testid="textai-providers">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="ki-anbieter-title" className="flex flex-1 items-center gap-2 font-display text-xl font-semibold">
          <PlugZap className="size-5 text-accent-text" aria-hidden /> KI-Anbieter
        </h2>
        <Button icon={<Plus className="size-4" aria-hidden />} onClick={() => setAdding(true)} data-testid="add-provider">
          Anbieter hinzufügen
        </Button>
      </div>
      <p className="text-sm text-muted">
        Hier legst du fest, wohin Text-Aufgaben (Rollen, Serienbibel, Handlung, Szenen) gehen dürfen. Transkription, Sprecheranalyse
        und Sprachsynthese laufen immer auf diesem Server. Externe Anbieter rechnen über ihre API ab – ein Chat-Abo (z. B. ChatGPT
        Plus) gilt dafür nicht.
      </p>
      <ModeChooser ov={ov} />
      {ov.test_cloud_redirect ? (
        <Notice tone="warning" icon={<FlaskConical className="size-4" aria-hidden />} title="Testmodus: Cloud-Ziele umgeleitet">
          Cloud-Verbindungen gehen in diesem Testbetrieb an einen lokalen Testserver mit erfundenen Antworten.
        </Notice>
      ) : null}
      {!ov.key_entry.allowed ? (
        <Notice tone="neutral" icon={<KeyRound className="size-4" aria-hidden />} title="Schlüsseleingabe im Browser gesperrt">
          {ov.key_entry.reason} Schlüssel über eine Secret-Datei auf dem Server funktionieren weiterhin (siehe Dokumentation
          „Text-KI“).
        </Notice>
      ) : null}
      {ov.profiles.length ? (
        <ul className="space-y-3" data-testid="provider-list">
          {ov.profiles.map((p) => (
            <li key={p.id}>
              <ProfileCard p={p} ov={ov} jobs={jobs} />
            </li>
          ))}
        </ul>
      ) : (
        <Notice tone="info" title="Noch keine Verbindung">
          Ohne Verbindung bleiben die Text-KI-Aufgaben gesperrt; manueller Skriptimport, Vertonung und Export funktionieren trotzdem.
        </Notice>
      )}
      <AdvancedInfo ov={ov} />
      {adding ? <AddProviderDialog ov={ov} onClose={() => setAdding(false)} /> : null}
    </section>
  )
}

function AdvancedInfo({ ov }: { ov: Overview }) {
  return (
    <details className="rounded-xl border border-line bg-surface-2" data-testid="textai-advanced">
      <summary className="cursor-pointer px-4 py-2.5 text-sm font-semibold">Erweitert</summary>
      <div className="space-y-3 px-4 pb-4 text-sm">
        <div>
          <p className="font-medium">Freigegebene eigene Server (Administration)</p>
          <p className="text-xs text-muted">
            Ollama und OpenAI-kompatible Server sind nur an diesen genauen Hosts und Ports erlaubt (Umgebungsvariable
            HOERWERK_TEXTAI_ALLOWED_TARGETS). HTTP nur bei „lokal“; Weiterleitungen werden nicht verfolgt.
          </p>
          {ov.allowed_targets.length ? (
            <ul className="mt-1 list-disc pl-5 font-mono text-xs">
              {ov.allowed_targets.map((a) => (
                <li key={`${a.host}:${a.port}`}>
                  {a.host}:{a.port} – {a.locality === 'local' ? 'lokal' : 'extern'} ({a.origin})
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-xs text-muted">Keine eigenen Ziele freigegeben.</p>
          )}
        </div>
        <div>
          <p className="font-medium">Vom Server bereitgestellte Schlüssel</p>
          <p className="text-xs text-muted">
            Namen von Secret-Dateien (<code>hoerwerk_textai_key_…</code>) bzw. Umgebungsvariablen (<code>HOERWERK_TEXTAI_KEY_…</code>).
            Inhalte werden nie angezeigt.
          </p>
          {ov.slots.length ? (
            <ul className="mt-1 list-disc pl-5 font-mono text-xs">
              {ov.slots.map((s) => (
                <li key={s.name}>
                  {s.name} ({s.origin === 'file' ? 'Datei' : 'Umgebung'})
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-xs text-muted">Keine bereitgestellt.</p>
          )}
        </div>
        <p className="text-xs text-muted">
          Cloud-Anbieter haben feste offizielle Adressen mit HTTPS und Zertifikatsprüfung. Ein Schlüssel ist an seine Verbindung und
          deren Ziel gebunden und geht nach einer Adressänderung nie automatisch an das neue Ziel.
        </p>
      </div>
    </details>
  )
}

// ----------------------------------------------------------------------------- Verbindungskarte
function ProfileCard({ p, ov, jobs }: { p: Profile; ov: Overview; jobs: Job[] }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const qc = useQueryClient()
  const [check, setCheck] = useState<CheckResult | null>(null)
  const [showModels, setShowModels] = useState(false)
  const [schemaOpen, setSchemaOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const [keyOpen, setKeyOpen] = useState(false)
  const [removeMode, setRemoveMode] = useState<'delete' | 'disable' | null>(null)
  const [pullModel, setPullModel] = useState(p.default_model)
  const info = kindInfo(ov, p.kind)
  const blocked = externalBlocked(ov, p)
  const test = useMutation({
    mutationFn: () => textaiApi.test(p.id),
    onSuccess: (r) => {
      setCheck(r)
      invalidate()
    },
  })
  const enable = useMutation({
    mutationFn: () => textaiApi.updateProfile(p.id, { enabled: true }),
    onSuccess: () => {
      toast.success('Verbindung aktiviert')
      invalidate()
    },
  })
  const pull = useMutation({
    mutationFn: () => textaiApi.pull(p.id, pullModel.trim()),
    onSuccess: (j) => {
      upsertJob(qc, j)
      void qc.invalidateQueries({ queryKey: qk.globalJobs })
      toast.info('Download gestartet', `${pullModel} wird in Ollama geladen.`)
    },
  })
  const pullJob = jobs.find((j) => j.kind === 'ollama_pull' && (j.params as { profile_id?: string }).profile_id === p.id)
  const canPull = p.kind === 'ollama' && p.locality === 'local' && !!info?.model_download
  const needsKeyUi = p.kind !== 'ollama'
  return (
    <article
      className={cn('rounded-xl border bg-surface-2 p-4', p.enabled ? 'border-line' : 'border-dashed border-line-strong opacity-90')}
      aria-label={`Verbindung ${p.name}`}
      data-testid="provider-card"
      data-kind={p.kind}
      data-name={p.name}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-1 text-base font-semibold">{p.name}</h3>
        <Badge tone="neutral">{p.kind_label}</Badge>
        <Badge tone={p.locality === 'external' ? 'warning' : 'info'} icon={p.locality === 'external' ? <Cloud className="size-3" aria-hidden /> : <HardDrive className="size-3" aria-hidden />}>
          {p.locality === 'external' ? 'Extern' : 'Lokal'}
        </Badge>
        {!p.enabled ? <Badge tone="neutral">Deaktiviert</Badge> : null}
        {p.enabled && p.usable ? (
          <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden />}>
            Bereit
          </Badge>
        ) : null}
        {p.enabled && !p.usable ? (
          <Badge tone="danger" wrap>
            {p.unusable_reason ?? 'Nicht nutzbar'}
          </Badge>
        ) : null}
        {p.legacy ? <Badge tone="neutral">Aus früherer Einstellung übernommen</Badge> : null}
        {p.test_redirect ? <Badge tone="warning">Testumleitung</Badge> : null}
      </div>
      <dl className="mt-3 grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[9rem_1fr]">
        <dt className="text-muted">Ziel</dt>
        <dd className="font-mono text-xs break-all" data-testid="provider-target">
          {p.target ?? p.base_url ?? '–'}
          {!p.target_allowed ? <span className="ml-2 font-sans text-danger">nicht freigegeben</span> : null}
        </dd>
        <dt className="text-muted">Standardmodell</dt>
        <dd className="font-mono text-xs">{p.default_model || '– (je Aufgabe wählen)'}</dd>
        <dt className="text-muted">Schlüssel</dt>
        <dd data-testid="provider-key">
          {keySourceLabel(p)}
          {p.key.source !== 'none' || p.key.required ? (
            <span className={cn('ml-2 text-xs', p.key.state === 'ok' ? 'text-success' : 'text-warning')}>· {KEY_STATE_LABEL[p.key.state]}</span>
          ) : null}
        </dd>
        <dt className="text-muted">Letzte Prüfung</dt>
        <dd className="text-xs">
          {p.last_check.at ? (
            <>
              {formatRelative(p.last_check.at)} ·{' '}
              <span className={p.last_check.ok ? 'text-success' : 'text-danger'}>{p.last_check.message}</span>
            </>
          ) : (
            'noch nicht geprüft'
          )}
        </dd>
      </dl>
      {p.needs_target_confirmation ? <ConfirmTargetForm p={p} /> : null}
      {blocked ? (
        <p className="mt-3 text-xs text-muted">
          Betriebsart „Nur lokal“: Dieses externe Ziel wird nicht kontaktiert (auch nicht für Tests oder Modelllisten).
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" icon={<PlugZap className="size-3.5" aria-hidden />} disabled={blocked || !p.enabled} loading={test.isPending} onClick={() => test.mutate()} data-testid="provider-test">
          Verbindung testen
        </Button>
        <Button size="sm" variant="secondary" icon={<ListChecks className="size-3.5" aria-hidden />} disabled={blocked || !p.enabled} onClick={() => setShowModels((v) => !v)} aria-expanded={showModels} data-testid="provider-models">
          Modelle abrufen
        </Button>
        <Button size="sm" variant="secondary" icon={<FlaskConical className="size-3.5" aria-hidden />} disabled={blocked || !p.enabled} onClick={() => setSchemaOpen(true)} data-testid="provider-schema-test">
          Schema-Test …
        </Button>
        {needsKeyUi ? (
          <Button size="sm" variant="secondary" icon={<KeyRound className="size-3.5" aria-hidden />} onClick={() => setKeyOpen(true)} data-testid="provider-key-manage">
            Schlüssel …
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={<Pencil className="size-3.5" aria-hidden />} onClick={() => setEditOpen(true)} data-testid="provider-edit">
          Bearbeiten
        </Button>
        {p.enabled ? (
          <Button size="sm" variant="ghost" icon={<Power className="size-3.5" aria-hidden />} onClick={() => setRemoveMode('disable')} data-testid="provider-disable">
            Deaktivieren
          </Button>
        ) : (
          <Button size="sm" variant="ghost" icon={<Power className="size-3.5" aria-hidden />} loading={enable.isPending} onClick={() => enable.mutate()} data-testid="provider-enable">
            Aktivieren
          </Button>
        )}
        <Button size="sm" variant="ghost" icon={<Trash2 className="size-3.5" aria-hidden />} onClick={() => setRemoveMode('delete')} data-testid="provider-delete">
          Löschen
        </Button>
      </div>
      {check ? (
        <div className="mt-3" data-testid="provider-check-result" data-ok={check.ok}>
          {check.ok ? (
            <Notice tone="success" title={check.message}>
              {check.version ? `Version ${check.version}. ` : ''}
              {check.note ?? 'Ein erfolgreicher Verbindungstest bestätigt keine strukturierte Generierung.'} Für die Bestätigung den
              Schema-Test nutzen.
            </Notice>
          ) : (
            <ErrorBox message={check.message} hint={check.hint} compact />
          )}
        </div>
      ) : null}
      {test.error ? <ErrorBox error={test.error} compact className="mt-3" /> : null}
      {enable.error ? <ErrorBox error={enable.error} compact className="mt-3" /> : null}
      {showModels && !blocked ? <ModelPicker p={p} /> : null}
      {canPull ? (
        <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-line pt-3">
          <Field label="Modell herunterladen (nur lokales Ollama)" className="min-w-[14rem] flex-1" help="Installationsdownload – getrennt vom KI-Betrieb. Cloud-Modelle sind gesperrt.">
            {({ id, describedBy }) => (
              <Input id={id} aria-describedby={describedBy} value={pullModel} onChange={(e) => setPullModel(e.target.value)} placeholder="z. B. qwen3:4b" data-testid="pull-model-input" />
            )}
          </Field>
          <Button
            size="sm"
            variant="secondary"
            icon={<Download className="size-3.5" aria-hidden />}
            disabled={!pullModel.trim() || isActive(pullJob) || !p.enabled}
            loading={pull.isPending || isActive(pullJob)}
            onClick={() => pull.mutate()}
            data-testid="pull-model"
          >
            Modell herunterladen
          </Button>
        </div>
      ) : null}
      {pull.error ? <ErrorBox error={pull.error} compact className="mt-2" /> : null}
      {pullJob && (isActive(pullJob) || pullJob.status === 'failed') ? <InlineJob job={pullJob} className="mt-2" /> : null}
      {schemaOpen ? <SchemaTestDialog p={p} onClose={() => setSchemaOpen(false)} /> : null}
      {editOpen ? <EditProfileDialog p={p} ov={ov} onClose={() => setEditOpen(false)} /> : null}
      {keyOpen ? <KeyDialog p={p} ov={ov} onClose={() => setKeyOpen(false)} /> : null}
      {removeMode ? <RemoveProfileDialog p={p} mode={removeMode} onClose={() => setRemoveMode(null)} /> : null}
    </article>
  )
}

function ConfirmTargetForm({ p }: { p: Profile }) {
  const invalidate = useInvalidate()
  const toast = useToast()
  const [pw, setPw] = useState('')
  const confirm = useMutation({
    mutationFn: () => textaiApi.confirmTarget(p.id, pw),
    onSuccess: () => {
      setPw('')
      toast.success('Ziel bestätigt')
      invalidate()
    },
    onError: () => setPw(''),
  })
  return (
    <div className="mt-3 space-y-2 rounded-xl border border-warning/40 bg-warning-soft p-3" data-testid="confirm-target">
      <p className="text-sm font-semibold text-warning">Bisheriges Ollama-Ziel bestätigen</p>
      <p className="text-xs text-fg/90">
        Diese Adresse stammt aus der Einstellung vor dem Update und steht nicht in der Freigabeliste des Servers. Bis zur Bestätigung
        werden keine Anfragen gesendet. Bestätige nur, wenn <span className="font-mono">{p.base_url}</span> dein eigener Ollama-Server ist.
      </p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (pw) confirm.mutate()
        }}
      >
        <Field label="Dein Anmeldepasswort" className="min-w-[12rem] flex-1">
          {({ id }) => <Input id={id} type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} />}
        </Field>
        <Button type="submit" size="sm" disabled={!pw} loading={confirm.isPending}>
          Ziel bestätigen
        </Button>
      </form>
      {confirm.error ? <ErrorBox error={confirm.error} compact /> : null}
    </div>
  )
}

// ----------------------------------------------------------------------------- Modelle
function ModelPicker({ p }: { p: Profile }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const [search, setSearch] = useState('')
  const [manual, setManual] = useState('')
  const models = useQuery({
    queryKey: textaiKeys.models(p.id),
    queryFn: () => textaiApi.models(p.id),
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const setDefault = useMutation({
    mutationFn: (model: string) => textaiApi.updateProfile(p.id, { default_model: model }),
    onSuccess: (r) => {
      toast.success('Standardmodell gespeichert', r.default_model)
      setManual('')
      invalidate()
    },
  })
  const list = useMemo(() => {
    const q = search.trim().toLowerCase()
    return (models.data?.models ?? []).filter((m) => !q || m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q))
  }, [models.data, search])
  return (
    <div className="mt-3 space-y-3 border-t border-line pt-3" data-testid="model-picker">
      {models.isPending ? <p className="text-sm text-muted">Modellliste wird abgerufen …</p> : null}
      {models.error ? <ErrorBox error={models.error} compact onRetry={() => void models.refetch()} /> : null}
      {models.data ? (
        <>
          <Field label="Modelle durchsuchen">
            {({ id }) => (
              <div className="relative">
                <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle" aria-hidden />
                <Input id={id} className="pl-9" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name oder Teil davon" data-testid="model-search" />
              </div>
            )}
          </Field>
          {models.data.hidden_remote ? (
            <p className="text-xs text-muted">{models.data.hidden_remote} Cloud-Modell(e) ausgeblendet – in Hörwerk gesperrt.</p>
          ) : null}
          <ul className="hw-scroll max-h-64 divide-y divide-line overflow-y-auto rounded-lg border border-line bg-surface-1" aria-label="Verfügbare Modelle">
            {list.map((m) => (
              <li key={m.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm" data-testid="model-option" data-model={m.id}>
                <span className="min-w-0 flex-1">
                  <span className="font-mono text-xs">{m.id}</span>
                  {m.label && m.label !== m.id ? <span className="ml-2 text-muted">{m.label}</span> : null}
                  <span className="block text-xs text-subtle">
                    {m.context_tokens ? `Kontext ${formatNumber(m.context_tokens)} Tokens` : 'Kontext unbekannt'}
                    {m.structured_output === true ? ' · strukturierte Ausgabe' : m.structured_output === false ? ' · ohne Schema-Ausgabe' : ''}
                  </span>
                </span>
                {p.default_model === m.id ? (
                  <Badge tone="success">Standard</Badge>
                ) : (
                  <Button size="sm" variant="ghost" loading={setDefault.isPending && setDefault.variables === m.id} onClick={() => setDefault.mutate(m.id)}>
                    Als Standard
                  </Button>
                )}
              </li>
            ))}
            {!list.length ? <li className="px-3 py-2 text-sm text-muted">Kein passendes Modell.</li> : null}
          </ul>
        </>
      ) : null}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (manual.trim()) setDefault.mutate(manual.trim())
        }}
      >
        <Field label="Modell-ID manuell eingeben" className="min-w-[14rem] flex-1" help="Hörwerk rät keine Modellnamen. Genau so eintragen, wie der Anbieter sie nennt.">
          {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={manual} onChange={(e) => setManual(e.target.value)} data-testid="model-manual" />}
        </Field>
        <Button type="submit" size="sm" variant="secondary" disabled={!manual.trim()} loading={setDefault.isPending}>
          Als Standard übernehmen
        </Button>
      </form>
      {setDefault.error ? <ErrorBox error={setDefault.error} compact /> : null}
    </div>
  )
}

// ----------------------------------------------------------------------------- Schema-Test
function SchemaTestDialog({ p, onClose }: { p: Profile; onClose: () => void }) {
  const invalidate = useInvalidate()
  const [model, setModel] = useState(p.default_model)
  const [info, setInfo] = useState<SchemaTestInfo | null>(null)
  const [result, setResult] = useState<SchemaTestResult | null>(null)
  const preview = useMutation({
    mutationFn: () => textaiApi.schemaTestPreview(p.id, model.trim()),
    onSuccess: (r) => {
      setInfo(r)
      setResult(null)
    },
  })
  const run = useMutation({
    mutationFn: () => textaiApi.schemaTest(p.id, model.trim()),
    onSuccess: (r) => {
      setResult(r)
      invalidate()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Schema-Test: ${p.name}`}
      description="Kurze strukturierte Anfrage mit erfundenen deutschen Beispieldaten – keine Projektdaten."
      size="md"
      testId="schema-test-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Schließen
          </Button>
          {info && !result ? (
            <Button loading={run.isPending} onClick={() => run.mutate()} data-testid="schema-test-confirm">
              {info.locality === 'external' ? 'Anfrage senden (ggf. kostenpflichtig)' : 'Anfrage senden'}
            </Button>
          ) : null}
        </>
      }
    >
      <div className="space-y-4">
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (model.trim()) preview.mutate()
          }}
        >
          <Field label="Modell" className="min-w-[12rem] flex-1">
            {({ id }) => <Input id={id} value={model} onChange={(e) => { setModel(e.target.value); setInfo(null); setResult(null) }} data-testid="schema-test-model" />}
          </Field>
          <Button type="submit" variant="secondary" disabled={!model.trim()} loading={preview.isPending} data-testid="schema-test-preview">
            Ziel und Kosten anzeigen
          </Button>
        </form>
        {preview.error ? <ErrorBox error={preview.error} compact /> : null}
        {info ? (
          <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[9rem_1fr]" data-testid="schema-test-info">
            <dt className="text-muted">Ziel</dt>
            <dd className="font-mono text-xs">{info.target ?? '–'} ({info.locality === 'external' ? 'extern' : 'lokal'})</dd>
            <dt className="text-muted">Modell</dt>
            <dd className="font-mono text-xs">{info.model}</dd>
            <dt className="text-muted">Daten</dt>
            <dd>{info.data}</dd>
            <dt className="text-muted">Umfang</dt>
            <dd>
              ca. {formatNumber(info.est_input_tokens)} Eingabe-, höchstens {formatNumber(info.max_output_tokens)} Ausgabe-Tokens, eine Anfrage
            </dd>
            <dt className="text-muted">Kosten</dt>
            <dd data-testid="schema-test-cost">{info.cost.text}</dd>
            <dt className="text-muted">Beispieltext</dt>
            <dd className="text-xs text-muted italic">{info.sample}</dd>
          </dl>
        ) : null}
        {run.error ? <ErrorBox error={run.error} compact /> : null}
        {result ? (
          <div data-testid="schema-test-result" data-ok={result.ok}>
            {result.ok ? (
              <Notice tone="success" icon={<ShieldCheck className="size-4" aria-hidden />} title={result.message}>
                <pre className="mt-1 text-xs whitespace-pre-wrap">{JSON.stringify(result.result, null, 2)}</pre>
                <p className="mt-1 text-xs">Ein bestandener Schema-Test ist keine Freigabe für Projektdaten.</p>
              </Notice>
            ) : (
              <ErrorBox message={result.message} hint={result.hint ?? null} compact />
            )}
          </div>
        ) : null}
      </div>
    </Dialog>
  )
}

// ----------------------------------------------------------------------------- Schlüssel
function KeyDialog({ p, ov, onClose }: { p: Profile; ov: Overview; onClose: () => void }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const [value, setValue] = useState('')
  const [slot, setSlot] = useState(p.key.slot ?? ov.slots[0]?.name ?? '')
  const [confirmRemove, setConfirmRemove] = useState(false)
  const store = useMutation({
    mutationFn: (v: string) => textaiApi.storeKey(p.id, v),
    onSuccess: () => {
      toast.success('Schlüssel verschlüsselt gespeichert', 'Er wird nie wieder angezeigt.')
      invalidate()
    },
    // Eingabe in jedem Fall leeren – der Schlüssel bleibt nicht im Formular
    onSettled: () => setValue(''),
  })
  const assign = useMutation({
    mutationFn: () => textaiApi.assignSlot(p.id, slot),
    onSuccess: () => {
      toast.success('Server-Schlüssel zugeordnet')
      invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: () => textaiApi.removeKey(p.id),
    onSuccess: () => {
      toast.success('Schlüssel entfernt')
      invalidate()
    },
  })
  const fresh = ov.profiles.find((x) => x.id === p.id) ?? p
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`Schlüssel: ${p.name}`} size="md" testId="key-dialog" description={`Status: ${KEY_STATE_LABEL[fresh.key.state]} · Herkunft: ${keySourceLabel(fresh)}`}>
      <div className="space-y-5">
        <p className="text-sm text-muted">
          Der Schlüssel gehört nur zu dieser Verbindung und ihrem Ziel <span className="font-mono">{fresh.target ?? fresh.base_url}</span>. Hörwerk zeigt
          gespeicherte Schlüssel nie wieder an – nur Status und Herkunft.
        </p>
        <section aria-labelledby="key-web" className="space-y-2">
          <h3 id="key-web" className="font-semibold">
            Im Browser eingeben (verschlüsselt in der Datenbank)
          </h3>
          {ov.key_entry.allowed ? (
            <form
              className="flex flex-wrap items-end gap-2"
              autoComplete="off"
              onSubmit={(e) => {
                e.preventDefault()
                if (value.trim()) store.mutate(value)
              }}
            >
              <Field label={fresh.key.source === 'none' ? 'API-Schlüssel' : 'Neuen API-Schlüssel eingeben (ersetzt den bisherigen)'} className="min-w-[14rem] flex-1">
                {({ id }) => (
                  <Input
                    id={id}
                    type="password"
                    autoComplete="new-password"
                    spellCheck={false}
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                    data-testid="key-input"
                  />
                )}
              </Field>
              <Button type="submit" disabled={!value.trim()} loading={store.isPending} data-testid="key-save">
                {fresh.key.source === 'none' ? 'Speichern' : 'Schlüssel ersetzen'}
              </Button>
            </form>
          ) : (
            <Notice tone="neutral" title="Gesperrt">
              {ov.key_entry.reason}
            </Notice>
          )}
          {store.error ? <ErrorBox error={store.error} compact /> : null}
        </section>
        <section aria-labelledby="key-slot" className="space-y-2">
          <h3 id="key-slot" className="font-semibold">
            Vom Server bereitgestellter Schlüssel (Secret-Datei)
          </h3>
          {ov.slots.length ? (
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Schlüsselname" className="min-w-[12rem] flex-1">
                {({ id }) => (
                  <Select id={id} value={slot} onChange={(e) => setSlot(e.target.value)} data-testid="key-slot-select">
                    {ov.slots.map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Button variant="secondary" disabled={!slot} loading={assign.isPending} onClick={() => assign.mutate()} data-testid="key-slot-assign">
                Zuordnen
              </Button>
            </div>
          ) : (
            <p className="text-sm text-muted">
              Keine Secret-Dateien bereitgestellt. Lege z. B. <code>hoerwerk_textai_key_openai</code> als Datei mit Rechten 0400 an und binde
              sie nur in die Dienste <code>api</code> und <code>worker</code> ein (siehe Dokumentation).
            </p>
          )}
          {assign.error ? <ErrorBox error={assign.error} compact /> : null}
        </section>
        {fresh.key.source !== 'none' ? (
          <div className="border-t border-line pt-3">
            <Button variant="danger" size="sm" icon={<Trash2 className="size-3.5" aria-hidden />} onClick={() => setConfirmRemove(true)} data-testid="key-remove">
              Schlüssel entfernen
            </Button>
          </div>
        ) : null}
        {remove.error ? <ErrorBox error={remove.error} compact /> : null}
      </div>
      <ConfirmDialog open={confirmRemove} onOpenChange={setConfirmRemove} title="Schlüssel entfernen?" confirmLabel="Entfernen" danger onConfirm={() => remove.mutateAsync()}>
        Die Verbindung bleibt erhalten, sendet aber keine Anfragen mehr, bis ein neuer Schlüssel hinterlegt ist. Lokale Funktionen sind nicht
        betroffen.
      </ConfirmDialog>
    </Dialog>
  )
}

// ----------------------------------------------------------------------------- Anlegen / Bearbeiten
interface ProfileForm {
  name: string
  kind: ProviderKind
  base_url: string
  default_model: string
  context_tokens: string
  send_temperature: boolean
  send_seed: boolean
  json_mode: 'schema' | 'json_object'
  reasoning_reserve: string
}

function formFromProfile(p: Profile): ProfileForm {
  const o = p.options as Record<string, unknown>
  return {
    name: p.name,
    kind: p.kind,
    base_url: p.base_url ?? '',
    default_model: p.default_model,
    context_tokens: String(p.context_tokens || ''),
    send_temperature: o.send_temperature !== false,
    send_seed: o.send_seed !== false,
    json_mode: o.json_mode === 'json_object' ? 'json_object' : 'schema',
    reasoning_reserve: o.reasoning_reserve !== undefined ? String(o.reasoning_reserve) : '',
  }
}

function optionsFromForm(f: ProfileForm, info: KindInfo | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  if (info?.capabilities.temperature) out.send_temperature = f.send_temperature
  if (info?.capabilities.seed) out.send_seed = f.send_seed
  if (f.kind === 'openai_compat') out.json_mode = f.json_mode
  if (f.reasoning_reserve.trim()) out.reasoning_reserve = Number(f.reasoning_reserve)
  return out
}

function ProfileFields({ f, set, ov, editing }: { f: ProfileForm; set: (patch: Partial<ProfileForm>) => void; ov: Overview; editing?: Profile }) {
  const info = kindInfo(ov, f.kind)
  const own = ov.allowed_targets.map((a) => `${a.host}:${a.port} (${a.locality === 'local' ? 'lokal' : 'extern'})`).join(', ')
  return (
    <div className="space-y-4">
      {!editing ? (
        <Field label="Anbieter-Typ">
          {({ id }) => (
            <Select
              id={id}
              value={f.kind}
              onChange={(e) => {
                const k = e.target.value as ProviderKind
                set({ kind: k, name: kindInfo(ov, k)?.label ?? k, base_url: k === 'ollama' ? 'http://ollama:11434' : '' })
              }}
              data-testid="provider-kind"
            >
              {ov.kinds.map((k) => (
                <option key={k.kind} value={k.kind} disabled={ov.mode === 'local' && k.cloud}>
                  {k.label}
                  {k.cloud ? ' (Cloud)' : ''}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <Field label="Name der Verbindung" help="Frei wählbar, z. B. „OpenAI Schreiben“. Mehrere Verbindungen desselben Typs sind möglich.">
        {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={f.name} onChange={(e) => set({ name: e.target.value })} data-testid="provider-name" />}
      </Field>
      {info?.base_url_editable ? (
        <Field
          label="Adresse des Servers"
          help={
            <>
              Nur vom Server freigegebene Ziele: {own || 'keine eingetragen'}. {editing ? 'Bei geänderter Adresse wird ein hinterlegter Schlüssel entfernt und nicht an das neue Ziel gesendet.' : ''}
            </>
          }
        >
          {({ id, describedBy }) => (
            <Input id={id} aria-describedby={describedBy} value={f.base_url} onChange={(e) => set({ base_url: e.target.value })} placeholder={f.kind === 'ollama' ? 'http://ollama:11434' : 'https://server:8443/v1'} data-testid="provider-base-url" />
          )}
        </Field>
      ) : (
        <p className="text-sm text-muted">
          Feste offizielle Adresse: <span className="font-mono">{info?.fixed_host}</span> (HTTPS mit Zertifikatsprüfung).
        </p>
      )}
      <Field label="Standardmodell (optional)" help="Genaue Modell-ID. Lässt sich später über „Modelle abrufen“ oder je Aufgabe wählen.">
        {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={f.default_model} onChange={(e) => set({ default_model: e.target.value })} data-testid="provider-default-model" />}
      </Field>
      {info?.notes.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted">
          {info.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      ) : null}
      <details className="rounded-lg border border-line bg-surface-2">
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium">Erweitert</summary>
        <div className="space-y-3 px-3 pb-3">
          <Field label="Kontextfenster (Tokens)" help="Für die Aufteilung langer Bücher (mit Sicherheitsreserve). Leer = Voreinstellung des Typs.">
            {({ id, describedBy }) => (
              <Input id={id} aria-describedby={describedBy} inputMode="numeric" value={f.context_tokens} onChange={(e) => set({ context_tokens: e.target.value.replace(/\D/g, '') })} />
            )}
          </Field>
          {info?.capabilities.temperature ? <Checkbox checked={f.send_temperature} onCheckedChange={(v) => set({ send_temperature: v })} label="Temperatur mitsenden" /> : null}
          {info?.capabilities.seed ? <Checkbox checked={f.send_seed} onCheckedChange={(v) => set({ send_seed: v })} label="Seed mitsenden (reproduzierbarer, falls unterstützt)" /> : null}
          {f.kind === 'openai_compat' ? (
            <Field label="Strukturierte Ausgabe" help="JSON-Modus nur, wenn der Server kein JSON-Schema kann – die Antwort wird dann lokal streng geprüft.">
              {({ id, describedBy }) => (
                <Select id={id} aria-describedby={describedBy} value={f.json_mode} onChange={(e) => set({ json_mode: e.target.value as ProfileForm['json_mode'] })} data-testid="provider-json-mode">
                  <option value="schema">JSON-Schema (empfohlen)</option>
                  <option value="json_object">JSON-Modus (sichtbar gewählt, lokale Prüfung)</option>
                </Select>
              )}
            </Field>
          ) : null}
          <Field label="Reserve für Denk-Tokens" help="Zusätzliche Ausgabereserve für Modelle mit internem Nachdenken. Leer = Voreinstellung.">
            {({ id, describedBy }) => (
              <Input id={id} aria-describedby={describedBy} inputMode="numeric" value={f.reasoning_reserve} onChange={(e) => set({ reasoning_reserve: e.target.value.replace(/\D/g, '') })} />
            )}
          </Field>
        </div>
      </details>
    </div>
  )
}

function AddProviderDialog({ ov, onClose }: { ov: Overview; onClose: () => void }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const firstKind = (ov.mode === 'local' ? 'ollama' : ov.kinds[0]?.kind ?? 'ollama') as ProviderKind
  const [f, setF] = useState<ProfileForm>({
    name: kindInfo(ov, firstKind)?.label ?? 'Ollama',
    kind: firstKind,
    base_url: firstKind === 'ollama' ? 'http://ollama:11434' : '',
    default_model: '',
    context_tokens: '',
    send_temperature: true,
    send_seed: true,
    json_mode: 'schema',
    reasoning_reserve: '',
  })
  const info = kindInfo(ov, f.kind)
  const create = useMutation({
    mutationFn: () =>
      textaiApi.createProfile({
        name: f.name.trim(),
        kind: f.kind,
        base_url: info?.base_url_editable ? f.base_url.trim() : null,
        default_model: f.default_model.trim(),
        context_tokens: f.context_tokens ? Number(f.context_tokens) : 0,
        options: optionsFromForm(f, info),
      }),
    onSuccess: (p) => {
      toast.success(
        'Verbindung angelegt',
        p.key.required && p.key.state !== 'ok' ? 'Als Nächstes: Schlüssel hinterlegen, dann „Verbindung testen“.' : 'Als Nächstes: „Verbindung testen“.',
      )
      invalidate()
      onClose()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Anbieter hinzufügen"
      description="Beim Anlegen wird nichts gesendet. Schlüssel hinterlegst du danach über „Schlüssel …“."
      size="md"
      testId="add-provider-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button loading={create.isPending} disabled={!f.name.trim() || (info?.base_url_editable && !f.base_url.trim())} onClick={() => create.mutate()} data-testid="provider-create">
            Anlegen
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <ProfileFields f={f} set={(patch) => setF((prev) => ({ ...prev, ...patch }))} ov={ov} />
        {ov.mode === 'local' && info?.cloud ? <Notice tone="warning">In der Betriebsart „Nur lokal“ sind Cloud-Anbieter gesperrt.</Notice> : null}
        {create.error ? <ErrorBox error={create.error} compact /> : null}
      </div>
    </Dialog>
  )
}

function EditProfileDialog({ p, ov, onClose }: { p: Profile; ov: Overview; onClose: () => void }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const [f, setF] = useState<ProfileForm>(() => formFromProfile(p))
  const info = kindInfo(ov, p.kind)
  const save = useMutation({
    mutationFn: () =>
      textaiApi.updateProfile(p.id, {
        name: f.name.trim(),
        base_url: info?.base_url_editable ? f.base_url.trim() : undefined,
        default_model: f.default_model.trim(),
        context_tokens: f.context_tokens ? Number(f.context_tokens) : undefined,
        options: optionsFromForm(f, info),
      }),
    onSuccess: (r) => {
      toast.success('Verbindung gespeichert', r.key.state === 'ziel_geaendert' || (p.key.source !== 'none' && r.key.source === 'none') ? 'Adresse geändert – Schlüssel bitte neu hinterlegen.' : undefined)
      invalidate()
      onClose()
    },
  })
  const urlChanged = info?.base_url_editable && f.base_url.trim() !== (p.base_url ?? '')
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Verbindung bearbeiten: ${p.name}`}
      size="md"
      testId="edit-provider-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button loading={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate()} data-testid="provider-save">
            Speichern
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <ProfileFields f={f} set={(patch) => setF((prev) => ({ ...prev, ...patch }))} ov={ov} editing={p} />
        {urlChanged && p.key.source !== 'none' ? (
          <Notice tone="warning" title="Neue Adresse">
            Der bisherige Schlüssel wird entfernt und nicht an das neue Ziel gesendet. Bestehende Freigaben gelten für das neue Ziel nicht.
          </Notice>
        ) : null}
        {save.error ? <ErrorBox error={save.error} compact /> : null}
      </div>
    </Dialog>
  )
}

function AffectedList({ a }: { a: Affected }) {
  if (!a.global_tasks.length && !a.projects.length && !a.active_jobs.length) {
    return <p className="text-sm text-muted">Keine Aufgabe und kein Projekt nutzt diese Verbindung.</p>
  }
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm" data-testid="affected-list">
      {a.global_tasks.length ? <li>Aufgabenzuordnung: {a.global_tasks.join(', ')}</li> : null}
      {a.projects.length ? <li>Projekte mit eigener Einstellung: {a.projects.map((x) => x.title).join(', ')}</li> : null}
      {a.active_jobs.length ? <li>{a.active_jobs.length} laufende(r) Auftrag/Aufträge – senden danach nichts mehr.</li> : null}
    </ul>
  )
}

function RemoveProfileDialog({ p, mode, onClose }: { p: Profile; mode: 'delete' | 'disable'; onClose: () => void }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const affected = useQuery({ queryKey: ['textai', 'affected', p.id], queryFn: () => textaiApi.affected(p.id), staleTime: 0 })
  const run = async () => {
    if (mode === 'delete') await textaiApi.deleteProfile(p.id)
    else await textaiApi.updateProfile(p.id, { enabled: false })
    toast.success(mode === 'delete' ? 'Verbindung gelöscht' : 'Verbindung deaktiviert')
    invalidate()
    onClose()
  }
  return (
    <ConfirmDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={mode === 'delete' ? `„${p.name}“ löschen?` : `„${p.name}“ deaktivieren?`}
      confirmLabel={mode === 'delete' ? 'Löschen' : 'Deaktivieren'}
      danger={mode === 'delete'}
      onConfirm={run}
      confirmDisabled={affected.isPending}
      testId="remove-provider-dialog"
    >
      <div className="space-y-2">
        <p className="text-sm font-medium">Betroffen:</p>
        {affected.isPending ? <p className="text-sm text-muted">Wird ermittelt …</p> : null}
        {affected.error ? <p className="text-sm text-danger">{errorMessage(affected.error).message}</p> : null}
        {affected.data ? <AffectedList a={affected.data} /> : null}
        <p className="flex items-start gap-1.5 text-xs text-muted">
          <Ban className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          Keine automatische Umleitung auf eine andere Verbindung: betroffene Aufgaben zeigen danach „Keine Text-KI zugeordnet“ bzw. „gesperrt“,
          bis du sie neu zuordnest. Vorhandene Ergebnisse bleiben erhalten.
          {mode === 'delete' ? ' Ein hinterlegter Schlüssel wird mit gelöscht.' : ''}
        </p>
      </div>
    </ConfirmDialog>
  )
}
