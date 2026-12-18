/**
 * Einrichtung → Verbrauch und Preise.
 *
 * Verbrauch je Projekt, Aufgabe, Verbindung und Modell – Schätzung, gemeldeter Verbrauch und „unbekannt“
 * bleiben getrennt; Währungen werden nie gemischt. Preise pflegt die Administration manuell (je Million
 * Tokens, mit Quelle und Stand). Hörwerk rät keine Preise; eine API-Schätzung ist keine Rechnung.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Coins, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { projectApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { textaiApi, textaiKeys, type ProviderKind, type UsageEntry, type UsageGroup } from '../../api/textai'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Field, Input, Select } from '../../components/ui/Field'
import { useToast } from '../../components/ui/Toast'
import { formatNumber, formatRelative } from '../../lib/format'
import { costCell } from './textaiLabels'

export function UsageTable({ summary, projectNames }: { summary: UsageGroup[]; projectNames?: Record<string, string> }) {
  if (!summary.length) return <p className="text-sm text-muted">Noch kein Verbrauch erfasst.</p>
  return (
    <div className="hw-scroll overflow-x-auto">
      <table className="w-full min-w-[760px] text-sm" data-testid="usage-table">
        <caption className="sr-only">Verbrauch der Text-KI</caption>
        <thead>
          <tr className="border-b border-line text-left text-xs text-muted">
            <th scope="col" className="py-2 pr-3 font-medium">Projekt</th>
            <th scope="col" className="py-2 pr-3 font-medium">Aufgabe</th>
            <th scope="col" className="py-2 pr-3 font-medium">Verbindung · Modell</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Anfragen</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Tokens ein / aus</th>
            <th scope="col" className="py-2 font-medium">Kosten</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {summary.map((g) => (
            <tr key={`${g.project_id}|${g.task}|${g.profile_name}|${g.model}|${g.currency}`} data-testid="usage-row">
              <td className="py-2 pr-3">
                {g.project_hidden ? 'Privates Projekt (anderes Konto)' : g.project_id ? (projectNames?.[g.project_id] ?? 'Projekt') : 'Schema-Test'}
              </td>
              <td className="py-2 pr-3">{g.task_label}</td>
              <td className="py-2 pr-3">
                {g.profile_name} · <span className="font-mono text-xs">{g.model}</span>{' '}
                <Badge tone={g.locality === 'external' ? 'warning' : 'neutral'}>{g.locality === 'external' ? 'extern' : 'lokal'}</Badge>
              </td>
              <td className="py-2 pr-3 text-right tabular-nums">{formatNumber(g.requests)}</td>
              <td className="py-2 pr-3 text-right tabular-nums">
                {formatNumber(g.input_tokens)} / {formatNumber(g.output_tokens)}
              </td>
              <td className="py-2">
                {costCell(g)}
                {g.unclear ? <Badge tone="danger" className="ml-2">{g.unclear}× unklar</Badge> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function UnclearEntries({ entries }: { entries: UsageEntry[] }) {
  const qc = useQueryClient()
  const toast = useToast()
  const resolve = useMutation({
    mutationFn: (v: { id: string; decision: 'verbraucht' | 'nicht_verbraucht' }) => textaiApi.resolveUsage(v.id, v.decision),
    onSuccess: () => {
      toast.success('Verbrauch geklärt')
      void qc.invalidateQueries({ queryKey: ['textai'] })
      void qc.invalidateQueries({ queryKey: ['p'] })
    },
  })
  const unclear = entries.filter((e) => e.status === 'unclear')
  if (!unclear.length) return null
  return (
    <Notice tone="warning" title="Ausgang unklar – Betrag bleibt reserviert" className="items-start">
      <p className="text-xs">
        Nach einer Zeitüberschreitung ist nicht sicher, ob der Anbieter die Anfrage berechnet hat. Prüfe die Verbrauchsübersicht beim Anbieter
        und kläre den Eintrag. Bis dahin wird dieselbe Anfrage nicht erneut gesendet.
      </p>
      <ul className="mt-2 space-y-2">
        {unclear.map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-2 text-sm" data-testid="usage-unclear" data-id={u.id}>
            <span className="min-w-0 flex-1">
              {formatRelative(u.created_at)} · {u.profile_name} · <span className="font-mono text-xs">{u.model}</span>
              {u.reserved_amount && u.currency ? ` · reserviert ${u.reserved_amount} ${u.currency}` : ''}
            </span>
            <Button size="sm" variant="secondary" loading={resolve.isPending && resolve.variables?.id === u.id && resolve.variables.decision === 'verbraucht'} onClick={() => resolve.mutate({ id: u.id, decision: 'verbraucht' })}>
              Als verbraucht buchen
            </Button>
            <Button size="sm" variant="ghost" loading={resolve.isPending && resolve.variables?.id === u.id && resolve.variables.decision === 'nicht_verbraucht'} onClick={() => resolve.mutate({ id: u.id, decision: 'nicht_verbraucht' })}>
              Nicht berechnet – freigeben
            </Button>
          </li>
        ))}
      </ul>
      {resolve.error ? <ErrorBox error={resolve.error} compact className="mt-2" /> : null}
    </Notice>
  )
}

const PRICE_KINDS: { id: Exclude<ProviderKind, 'ollama'>; label: string }[] = [
  { id: 'openai', label: 'OpenAI' },
  { id: 'anthropic', label: 'Anthropic' },
  { id: 'gemini', label: 'Google Gemini' },
  { id: 'openai_compat', label: 'OpenAI-kompatibel' },
]

function PriceTable() {
  const qc = useQueryClient()
  const toast = useToast()
  const prices = useQuery({ queryKey: textaiKeys.prices, queryFn: textaiApi.prices })
  const [form, setForm] = useState({
    provider_kind: 'openai' as string,
    model: '',
    currency: 'USD',
    input_per_mtok: '',
    output_per_mtok: '',
    cached_input_per_mtok: '',
    source: '',
    as_of: new Date().toISOString().slice(0, 10),
  })
  const [deactivate, setDeactivate] = useState<string | null>(null)
  const add = useMutation({
    mutationFn: () => textaiApi.addPrice({ ...form, model: form.model.trim(), cached_input_per_mtok: form.cached_input_per_mtok || null }),
    onSuccess: () => {
      toast.success('Preis gespeichert', 'Neue Version; die bisherige bleibt zur Nachvollziehbarkeit erhalten.')
      setForm({ ...form, model: '', input_per_mtok: '', output_per_mtok: '', cached_input_per_mtok: '' })
      void qc.invalidateQueries({ queryKey: ['textai'] })
    },
  })
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [k]: e.target.value })
  const valid = form.model.trim() && form.input_per_mtok && form.output_per_mtok && form.source.trim().length >= 3 && /^[A-Z]{3}$/.test(form.currency)
  return (
    <div className="space-y-3" data-testid="price-table">
      <h3 className="font-semibold">Preistabelle (je Million Tokens)</h3>
      <p className="text-xs text-muted">{prices.data?.note ?? 'Preise werden manuell gepflegt.'} Ohne Preis zeigt Hörwerk „Kosten unbekannt“ – nie 0.</p>
      {prices.error ? <ErrorBox error={prices.error} compact /> : null}
      {prices.data?.prices.length ? (
        <div className="hw-scroll overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-muted">
                <th scope="col" className="py-2 pr-3 font-medium">Anbieter · Modell</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Eingabe</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Ausgabe</th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">Cache</th>
                <th scope="col" className="py-2 pr-3 font-medium">Quelle · Stand · Version</th>
                <th scope="col" className="py-2 font-medium"><span className="sr-only">Aktion</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {prices.data.prices.map((p) => (
                <tr key={p.id} className={p.active ? '' : 'text-subtle'} data-testid="price-row">
                  <td className="py-2 pr-3">
                    {p.provider_kind} · <span className="font-mono text-xs">{p.model}</span> {p.active ? null : <Badge tone="neutral">inaktiv</Badge>}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">{p.input_per_mtok} {p.currency}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{p.output_per_mtok} {p.currency}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{p.cached_input_per_mtok ? `${p.cached_input_per_mtok} ${p.currency}` : '–'}</td>
                  <td className="py-2 pr-3 text-xs">{p.source} · {p.as_of} · v{p.version}</td>
                  <td className="py-2">
                    {p.active ? (
                      <Button size="sm" variant="ghost" icon={<Trash2 className="size-3.5" aria-hidden />} onClick={() => setDeactivate(p.id)} aria-label={`Preis für ${p.model} deaktivieren`}>
                        Deaktivieren
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-muted">Noch keine Preise hinterlegt.</p>
      )}
      <form
        className="grid gap-3 rounded-xl border border-line bg-surface-2 p-3 md:grid-cols-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (valid) add.mutate()
        }}
        data-testid="price-form"
      >
        <Field label="Anbieter">
          {({ id }) => (
            <Select id={id} value={form.provider_kind} onChange={set('provider_kind')}>
              {PRICE_KINDS.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Modell-ID">{({ id }) => <Input id={id} value={form.model} onChange={set('model')} />}</Field>
        <Field label="Währung" help="ISO-Code, z. B. USD oder EUR">
          {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={form.currency} maxLength={3} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} />}
        </Field>
        <Field label="Stand (Datum)">{({ id }) => <Input id={id} type="date" value={form.as_of} onChange={set('as_of')} />}</Field>
        <Field label="Eingabe je Mio. Tokens">{({ id }) => <Input id={id} inputMode="decimal" value={form.input_per_mtok} onChange={set('input_per_mtok')} />}</Field>
        <Field label="Ausgabe je Mio. Tokens">{({ id }) => <Input id={id} inputMode="decimal" value={form.output_per_mtok} onChange={set('output_per_mtok')} />}</Field>
        <Field label="Cache-Eingabe (optional)">{({ id }) => <Input id={id} inputMode="decimal" value={form.cached_input_per_mtok} onChange={set('cached_input_per_mtok')} />}</Field>
        <Field label="Quelle" help="z. B. offizielle Preisseite des Anbieters">
          {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={form.source} onChange={set('source')} />}
        </Field>
        <div className="md:col-span-4">
          <Button type="submit" variant="secondary" icon={<Plus className="size-4" aria-hidden />} disabled={!valid} loading={add.isPending}>
            Preis hinzufügen
          </Button>
          {add.error ? <ErrorBox error={add.error} compact className="mt-2" /> : null}
        </div>
      </form>
      <ConfirmDialog
        open={!!deactivate}
        onOpenChange={(o) => !o && setDeactivate(null)}
        title="Preis deaktivieren?"
        confirmLabel="Deaktivieren"
        onConfirm={async () => {
          if (deactivate) await textaiApi.deactivatePrice(deactivate)
          void qc.invalidateQueries({ queryKey: ['textai'] })
        }}
      >
        Ohne aktiven Preis werden Kosten für dieses Modell als „unbekannt“ angezeigt. Bei aktivem Projektlimit werden externe Anfragen dann
        gesperrt.
      </ConfirmDialog>
    </div>
  )
}

export function UsageSection() {
  const usage = useQuery({ queryKey: textaiKeys.usage(), queryFn: () => textaiApi.usage() })
  const projects = useQuery({ queryKey: qk.projects, queryFn: projectApi.list })
  const names = Object.fromEntries((projects.data ?? []).map((p) => [p.id, p.title]))
  return (
    <section className="hw-card space-y-5 p-5" aria-labelledby="ki-verbrauch-title" data-testid="usage-section">
      <h2 id="ki-verbrauch-title" className="flex items-center gap-2 font-display text-xl font-semibold">
        <Coins className="size-5 text-accent-text" aria-hidden /> Verbrauch und Preise
      </h2>
      <p className="text-sm text-muted">
        {usage.data?.note ?? 'API-Schätzung bzw. vom Anbieter gemeldeter Verbrauch – keine verbindliche Rechnung.'} Ein Projektlimit legst du
        unter Projekt → KI-Einstellungen fest.
      </p>
      {usage.error ? <ErrorBox error={usage.error} compact onRetry={() => void usage.refetch()} /> : null}
      {usage.data ? (
        <>
          <UnclearEntries entries={usage.data.entries} />
          <UsageTable summary={usage.data.summary} projectNames={names} />
        </>
      ) : null}
      <PriceTable />
    </section>
  )
}
