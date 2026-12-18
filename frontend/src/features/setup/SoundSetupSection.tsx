/**
 * Einrichtung → Soundstudio: Betriebsart (Nur lokal / Hybrid / Online), Anbieter Freesound und Openverse,
 * Schlüssel, Verbindungstest und Freesound-Anmeldung (OAuth2 mit PKCE).
 *
 * Gespeicherte Schlüssel kommen nie zum Browser zurück – nur ihre Herkunft. Eingabefelder werden nach dem
 * Senden geleert. Ein Verbindungstest ist eine ausdrückliche Aktion und gilt nicht als Projektfreigabe.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, KeyRound, LogIn, PlugZap, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { soundApi, soundKeys, type ProviderTest, type SoundConfig, type SoundMode } from '../../api/sound'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Field, Input, Segmented, Switch } from '../../components/ui/Field'
import { PageSpinner } from '../../components/ui/Spinner'
import { useToast } from '../../components/ui/Toast'
import { formatBytes, formatDateTime } from '../../lib/format'
import { MODE_HELP, secretSourceLabel } from '../steps/sound/soundLogic'

export function SoundSetupSection() {
  const cfg = useQuery({ queryKey: soundKeys.config, queryFn: soundApi.config })
  if (cfg.isPending) return <PageSpinner />
  if (cfg.error) return <ErrorBox error={cfg.error} onRetry={() => void cfg.refetch()} />
  return <SoundSetup cfg={cfg.data} />
}

function SoundSetup({ cfg }: { cfg: SoundConfig }) {
  const qc = useQueryClient()
  const toast = useToast()
  const setData = (c: SoundConfig) => qc.setQueryData(soundKeys.config, { ...c, user_allowed: cfg.user_allowed })
  const save = useMutation({
    mutationFn: soundApi.saveConfig,
    onSuccess: (c) => {
      setData(c)
      void qc.invalidateQueries({ queryKey: ['p'] })
      toast.success('Gespeichert')
    },
  })
  return (
    <div className="space-y-6" data-testid="sound-setup">
      {cfg.offline ? (
        <Notice tone="warning" title="Offline konfiguriert">
          HOERWERK_SOUND_OFFLINE ist gesetzt: Online-Geräuschsuchen sind für die gesamte Installation gesperrt –
          unabhängig von dieser Einstellung.
        </Notice>
      ) : null}
      {cfg.test_mode ? (
        <Notice tone="warning" title="Testmodus">
          Freesound und Openverse sind auf einen lokalen Testserver umgeleitet. Es werden keine echten Anbieter kontaktiert.
        </Notice>
      ) : null}
      <section className="hw-card space-y-3 p-5" aria-labelledby="sound-mode">
        <h2 id="sound-mode" className="font-display text-xl font-semibold">
          Betriebsart der Geräuschsuche
        </h2>
        <Segmented<SoundMode>
          label="Betriebsart"
          value={cfg.mode}
          disabled={save.isPending}
          options={cfg.modes.map((m) => ({ value: m.id, label: m.label }))}
          onChange={(v) => save.mutate({ mode: v })}
        />
        <p className="text-sm text-muted" data-testid="sound-mode-help">
          {MODE_HELP[cfg.mode]} Online-Suchen brauchen zusätzlich die Berechtigung des Kontos und die Freigabe im
          jeweiligen Projekt. Die Betriebsart der Text-KI ist davon unabhängig.
        </p>
        <Notice tone="info" title="Was bei Online-Suchen übertragen wird">
          {cfg.transfer_notice}
        </Notice>
        <p className="text-xs text-subtle">
          Grenzen: Downloads bis {formatBytes(cfg.limits.max_download_bytes)} und {Math.round(cfg.limits.max_duration_s)} s,
          Bibliothek bis {formatBytes(cfg.limits.library_max_bytes)}, Suchergebnisse werden {cfg.limits.cache_hours} h
          zwischengespeichert.
        </p>
        {save.error ? <ErrorBox error={save.error} compact /> : null}
      </section>
      <FreesoundCard cfg={cfg} onConfig={setData} />
      <OpenverseCard cfg={cfg} onConfig={setData} />
    </div>
  )
}

function TestResult({ r }: { r: ProviderTest | null }) {
  if (!r) return null
  return r.ok ? (
    <Notice tone="success" title="Verbindung erfolgreich">
      Der Anbieter hat eine neutrale Testanfrage beantwortet.
    </Notice>
  ) : (
    <ErrorBox message={r.message ?? 'Verbindung fehlgeschlagen.'} hint={r.hint ?? null} compact />
  )
}

function FreesoundCard({ cfg, onConfig }: { cfg: SoundConfig; onConfig: (c: SoundConfig) => void }) {
  const toast = useToast()
  const fs = cfg.freesound
  const [key, setKey] = useState('')
  const [clientId, setClientId] = useState(fs.oauth_client_id)
  const [clientSecret, setClientSecret] = useState('')
  const [oauth, setOauth] = useState<{ url: string; state: string } | null>(null)
  const [code, setCode] = useState('')
  const [test, setTest] = useState<ProviderTest | null>(null)
  const [error, setError] = useState<unknown>(null)
  const run = <T,>(fn: () => Promise<T>, after?: (r: T) => void) => {
    setError(null)
    return fn().then(after, setError)
  }
  const fromFile = fs.key_source === 'datei' || fs.key_source === 'umgebung'
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="fs-title" data-testid="freesound-card">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="fs-title" className="mr-auto font-display text-xl font-semibold">
          Freesound
        </h2>
        {fs.cooling_s > 0 ? <Badge tone="warning">Ratenlimit – Pause {Math.ceil(fs.cooling_s)} s</Badge> : null}
        <Switch checked={fs.enabled} onCheckedChange={(v) => void run(() => soundApi.saveConfig({ freesound: { enabled: v } }), onConfig)} label="Eingeschaltet" />
      </div>
      <p className="text-sm text-muted">{fs.note}</p>
      <div className="space-y-2">
        <p className="text-sm">
          API-Schlüssel: <strong data-testid="fs-key-source">{secretSourceLabel(fs.key_source)}</strong>
        </p>
        {!fromFile ? (
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              void run(
                () => soundApi.saveSecret('freesound', { value: key.trim() }),
                (c) => {
                  setKey('')
                  onConfig(c)
                  toast.success('Schlüssel verschlüsselt gespeichert')
                },
              )
            }}
          >
            <Field label="Neuer API-Schlüssel" className="min-w-[16rem] flex-1">
              {({ id }) => <Input id={id} type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} data-testid="fs-key-input" />}
            </Field>
            <Button type="submit" icon={<KeyRound className="size-4" aria-hidden />} disabled={key.trim().length < 8}>
              Speichern
            </Button>
            {fs.key_source ? (
              <Button
                variant="ghost"
                icon={<Trash2 className="size-4" aria-hidden />}
                onClick={() => void run(() => soundApi.deleteSecret('freesound'), onConfig)}
              >
                Entfernen
              </Button>
            ) : null}
          </form>
        ) : (
          <p className="text-xs text-muted">Der Schlüssel wird über Datei bzw. Umgebungsvariable bereitgestellt und hier nicht überschrieben.</p>
        )}
      </div>
      <Button
        icon={<PlugZap className="size-4" aria-hidden />}
        disabled={cfg.offline || !fs.key_source}
        onClick={() => void run(() => soundApi.testProvider('freesound'), setTest)}
        data-testid="fs-test"
      >
        Verbindung testen
      </Button>
      <TestResult r={test} />
      <details className="rounded-xl border border-line p-3">
        <summary className="cursor-pointer text-sm font-semibold">Anmeldung für Originaldateien (OAuth2, optional)</summary>
        <div className="mt-3 space-y-3">
          <p className="text-sm text-muted">
            Ohne Anmeldung lädt Hörwerk die von Freesound angebotenen Vorschauversionen (MP3/OGG). Für Originaldateien ist
            eine Anmeldung mit einer eigenen Freesound-API-Anwendung nötig.
          </p>
          <p className="text-sm">
            Status:{' '}
            <strong>
              {fs.oauth_connected
                ? `verbunden${fs.oauth_expires_at ? ` (gültig bis ${formatDateTime(new Date(fs.oauth_expires_at * 1000).toISOString())})` : ''}`
                : 'nicht verbunden'}
            </strong>{' '}
            · Client-Secret: {secretSourceLabel(fs.client_secret_source)}
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Client-ID">{({ id }) => <Input id={id} value={clientId} onChange={(e) => setClientId(e.target.value)} />}</Field>
            <Field label="Client-Secret (wird verschlüsselt gespeichert)">
              {({ id }) => <Input id={id} type="password" autoComplete="off" value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} />}
            </Field>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              onClick={() =>
                void run(
                  async () => {
                    let c = await soundApi.saveConfig({ freesound: { oauth_client_id: clientId.trim() } })
                    if (clientSecret.trim()) c = await soundApi.saveSecret('freesound_client_secret', { value: clientSecret.trim() })
                    return c
                  },
                  (c) => {
                    setClientSecret('')
                    onConfig(c)
                    toast.success('Zugangsdaten gespeichert')
                  },
                )
              }
            >
              Zugangsdaten speichern
            </Button>
            <Button
              size="sm"
              icon={<LogIn className="size-3.5" aria-hidden />}
              disabled={cfg.offline || !fs.oauth_client_id}
              onClick={() => void run(() => soundApi.oauthStart(), (r) => setOauth({ url: r.authorize_url, state: r.state }))}
            >
              Mit Freesound verbinden
            </Button>
            {fs.oauth_connected ? (
              <Button size="sm" variant="ghost" onClick={() => void run(() => soundApi.deleteSecret('freesound_oauth'), onConfig)}>
                Verbindung trennen
              </Button>
            ) : null}
          </div>
          {oauth ? (
            <div className="space-y-2 rounded-lg bg-surface-2 p-3 text-sm">
              <p>
                1.{' '}
                <a href={oauth.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-accent-text hover:underline">
                  Bei Freesound anmelden <ExternalLink className="size-3.5" aria-hidden />
                </a>{' '}
                und den Zugriff erlauben. 2. Den angezeigten Code hier eintragen (10 Minuten gültig).
              </p>
              <form
                className="flex flex-wrap items-end gap-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  void run(
                    () => soundApi.oauthFinish(code.trim(), oauth.state),
                    (c) => {
                      setOauth(null)
                      setCode('')
                      onConfig(c)
                      toast.success('Mit Freesound verbunden')
                    },
                  )
                }}
              >
                <Field label="Code" className="min-w-[12rem] flex-1">
                  {({ id }) => <Input id={id} autoComplete="off" value={code} onChange={(e) => setCode(e.target.value)} />}
                </Field>
                <Button type="submit" disabled={code.trim().length < 4}>
                  Abschließen
                </Button>
              </form>
            </div>
          ) : null}
        </div>
      </details>
      {error ? <ErrorBox error={error} compact /> : null}
    </section>
  )
}

function OpenverseCard({ cfg, onConfig }: { cfg: SoundConfig; onConfig: (c: SoundConfig) => void }) {
  const toast = useToast()
  const ov = cfg.openverse
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [test, setTest] = useState<ProviderTest | null>(null)
  const [error, setError] = useState<unknown>(null)
  const run = <T,>(fn: () => Promise<T>, after?: (r: T) => void) => {
    setError(null)
    return fn().then(after, setError)
  }
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="ov-title" data-testid="openverse-card">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="ov-title" className="mr-auto font-display text-xl font-semibold">
          Openverse
        </h2>
        {ov.cooling_s > 0 ? <Badge tone="warning">Ratenlimit – Pause {Math.ceil(ov.cooling_s)} s</Badge> : null}
        <Switch checked={ov.enabled} onCheckedChange={(v) => void run(() => soundApi.saveConfig({ openverse: { enabled: v } }), onConfig)} label="Eingeschaltet" />
      </div>
      <p className="text-sm text-muted">
        {ov.note} Openverse dient als Ausweichquelle, wenn Freesound nicht verfügbar ist oder nichts Passendes liefert.
      </p>
      <p className="text-sm">
        Zugangsdaten: <strong>{secretSourceLabel(ov.client_source)}</strong>
      </p>
      <form
        className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]"
        onSubmit={(e) => {
          e.preventDefault()
          void run(
            () => soundApi.saveSecret('openverse_client', { client_id: clientId.trim(), client_secret: clientSecret.trim() }),
            (c) => {
              setClientId('')
              setClientSecret('')
              onConfig(c)
              toast.success('Zugangsdaten verschlüsselt gespeichert')
            },
          )
        }}
      >
        <Field label="Client-ID">{({ id }) => <Input id={id} autoComplete="off" value={clientId} onChange={(e) => setClientId(e.target.value)} />}</Field>
        <Field label="Client-Secret">
          {({ id }) => <Input id={id} type="password" autoComplete="off" value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} />}
        </Field>
        <div className="flex items-end gap-2">
          <Button type="submit" disabled={!clientId.trim() || !clientSecret.trim()}>
            Speichern
          </Button>
          {ov.client_source ? (
            <Button variant="ghost" onClick={() => void run(() => soundApi.deleteSecret('openverse_client'), onConfig)}>
              Entfernen
            </Button>
          ) : null}
        </div>
      </form>
      <Button icon={<PlugZap className="size-4" aria-hidden />} disabled={cfg.offline} onClick={() => void run(() => soundApi.testProvider('openverse'), setTest)} data-testid="ov-test">
        Verbindung testen
      </Button>
      <TestResult r={test} />
      {error ? <ErrorBox error={error} compact /> : null}
    </section>
  )
}
