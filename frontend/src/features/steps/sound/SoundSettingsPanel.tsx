import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Globe2, ShieldOff } from 'lucide-react'
import { useState } from 'react'
import { projectApi } from '../../../api/endpoints'
import { soundApi, type Automation, type Intensity, type SoundOverview, type SoundSettings } from '../../../api/sound'
import type { Project, ProjectKind } from '../../../api/types'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Segmented, Slider, Switch } from '../../../components/ui/Field'
import { useToast } from '../../../components/ui/Toast'
import { formatDateTime } from '../../../lib/format'
import { AUTOMATION_HELP, AUTOMATION_LABEL } from './soundLogic'

type Editable = Partial<Omit<SoundSettings, 'online_consent_at'>>

const POLICY: (keyof SoundSettings)[] = ['commercial_use', 'allow_nc', 'allow_by_sa']

/** Projektbezogene Einstellungen: Projekttyp, Umfang, Automatik, Lizenzrichtlinie, Online-Freigabe. */
export function SoundSettingsPanel({ projectId, project, overview }: { projectId: string; project: Project; overview: SoundOverview }) {
  const qc = useQueryClient()
  const toast = useToast()
  const s = overview.settings
  const [conf, setConf] = useState(s.min_confidence)
  const [askOnline, setAskOnline] = useState(false)
  const refresh = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })
  const save = useMutation({
    mutationFn: (body: Editable) => soundApi.saveSettings(projectId, body),
    onSuccess: (_r, body) => {
      refresh()
      if (POLICY.some((k) => k in body)) toast.success('Lizenzrichtlinie geändert', 'Bestehende Freigaben werden zur erneuten Prüfung aufgehoben.')
    },
  })
  const kind = useMutation({
    mutationFn: (k: ProjectKind) => projectApi.patch(projectId, { kind: k }),
    onSuccess: (p) => {
      refresh()
      void qc.invalidateQueries({ queryKey: ['projects'] })
      toast.success(p.kind === 'radio_play' ? 'Projekt ist jetzt ein Hörspiel' : 'Projekt ist jetzt ein Hörbuch')
    },
  })
  const revoke = useMutation({ mutationFn: () => soundApi.revokeOnline(projectId), onSuccess: refresh })
  const set = (body: Editable) => save.mutate(body)
  const o = overview.online

  return (
    <section className="space-y-6" aria-labelledby="sound-settings" data-testid="sound-settings">
      <h2 id="sound-settings" className="font-display text-lg font-semibold">
        Einstellungen des Soundstudios
      </h2>
      <div className="hw-card space-y-4 p-4">
        <div>
          <span className="hw-label">Projekttyp</span>
          <Segmented<ProjectKind>
            label="Projekttyp"
            value={project.kind}
            disabled={kind.isPending}
            options={[
              { value: 'audiobook', label: 'Hörbuch' },
              { value: 'radio_play', label: 'Hörspiel' },
            ]}
            onChange={(v) => kind.mutate(v)}
          />
          <p className="mt-1 text-xs text-muted">
            Der Typ ändert keine Daten. Ein Hörspiel schaltet das Soundstudio ein; beim Wechsel zum Hörbuch bleibt dein
            Vertonungsplan erhalten.
          </p>
        </div>
        <Switch checked={s.enabled} onCheckedChange={(v) => set({ enabled: v })} label="Soundstudio für dieses Projekt verwenden" />
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <Switch checked={s.use_sfx} onCheckedChange={(v) => set({ use_sfx: v })} label="Geräusche" />
          <Switch checked={s.use_ambience} onCheckedChange={(v) => set({ use_ambience: v })} label="Atmosphäre" />
          <Switch checked={s.use_music} onCheckedChange={(v) => set({ use_music: v })} label="Musik" />
        </div>
        <div>
          <span className="hw-label">Intensität</span>
          <Segmented<Intensity>
            label="Intensität"
            value={s.intensity}
            options={overview.intensities.map((i) => ({ value: i.id, label: i.label }))}
            onChange={(v) => set({ intensity: v })}
          />
          <p className="mt-1 text-xs text-muted">Begrenzt, wie viele Geräusche je Szene geplant werden – gegen Übervertonung.</p>
        </div>
      </div>

      <div className="hw-card space-y-4 p-4">
        <h3 className="font-semibold">Automatisierung</h3>
        <Segmented<Automation>
          label="Automatisierungsstufe"
          value={s.automation}
          options={(['manual', 'assisted', 'automatic'] as Automation[]).map((a) => ({ value: a, label: AUTOMATION_LABEL[a] }))}
          onChange={(v) => set({ automation: v })}
        />
        <p className="text-sm text-muted">{AUTOMATION_HELP[s.automation]}</p>
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <Switch checked={s.auto_plan} onCheckedChange={(v) => set({ auto_plan: v })} label="Automatisch planen" />
          <Switch checked={s.auto_search} onCheckedChange={(v) => set({ auto_search: v })} label="Nach der Planung suchen" />
          <Switch checked={s.auto_import} onCheckedChange={(v) => set({ auto_import: v })} label="Sicher passende Treffer übernehmen" />
          <Switch checked={s.require_confirmation} onCheckedChange={(v) => set({ require_confirmation: v })} label="Übernahmen bestätigen lassen" />
        </div>
        <div className="max-w-md">
          <span className="hw-label">Mindestkonfidenz für automatische Übernahme</span>
          <Slider
            label="Mindestkonfidenz"
            value={conf}
            min={0.3}
            max={0.99}
            step={0.01}
            onValueChange={setConf}
            onValueCommit={(v) => set({ min_confidence: v })}
            format={(v) => `${Math.round(v * 100)} %`}
          />
        </div>
      </div>

      <div className="hw-card space-y-4 p-4">
        <h3 className="font-semibold">Lizenzrichtlinie</h3>
        <Switch checked={s.commercial_use} onCheckedChange={(v) => set({ commercial_use: v })} label="Kommerzielle Nutzung geplant" />
        <Switch
          checked={s.allow_nc}
          disabled={s.commercial_use}
          onCheckedChange={(v) => set({ allow_nc: v })}
          label="Nicht-kommerzielle Lizenzen (NC) zulassen"
        />
        {s.commercial_use ? <p className="text-xs text-muted">Bei kommerzieller Nutzung sind NC-Lizenzen nie zulässig.</p> : null}
        <Switch checked={s.allow_by_sa} onCheckedChange={(v) => set({ allow_by_sa: v })} label="„Weitergabe unter gleichen Bedingungen“ (BY-SA) zulassen" />
        <p className="text-xs text-muted">
          CC0 und gemeinfreie Dateien sind immer zulässig. Dateien mit Namensnennung erscheinen automatisch in den Credits.
          Unbekannte Lizenzen werden nie ungeprüft verwendet.
        </p>
      </div>

      <div className="hw-card space-y-3 p-4" data-testid="online-consent">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="mr-auto font-semibold">Online-Geräuschsuche</h3>
          {o.allowed ? (
            <Badge tone="accent" icon={<Globe2 className="size-3" aria-hidden />}>
              freigegeben
            </Badge>
          ) : (
            <Badge>gesperrt</Badge>
          )}
        </div>
        <p className="text-sm text-muted">
          Betriebsart der Installation: <strong>{o.mode === 'local' ? 'Nur lokal' : o.mode === 'hybrid' ? 'Hybrid' : 'Online'}</strong>
          {o.offline ? ' · offline konfiguriert' : ''}
          {o.providers.length ? ` · Anbieter: ${o.providers.map((p) => p.label).join(', ')}` : ''}
        </p>
        {!o.allowed && o.reason ? <p className="text-sm" data-testid="online-reason">{o.reason}</p> : null}
        <Notice tone="info" title="Was übertragen wird">
          <span data-testid="transfer-notice">{o.transfer_notice}</span>
        </Notice>
        {s.online_consent_at ? (
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm text-muted">Für dieses Projekt freigegeben am {formatDateTime(s.online_consent_at)}.</p>
            <Button size="sm" icon={<ShieldOff className="size-3.5" aria-hidden />} loading={revoke.isPending} onClick={() => revoke.mutate()} data-testid="revoke-online">
              Freigabe widerrufen
            </Button>
          </div>
        ) : (
          <Button
            icon={<Globe2 className="size-4" aria-hidden />}
            disabled={!o.user_allowed || o.offline || o.mode === 'local'}
            onClick={() => setAskOnline(true)}
            data-testid="grant-online"
          >
            Online-Suche für dieses Projekt freigeben
          </Button>
        )}
        {!o.user_allowed ? <p className="text-xs text-muted">Dein Konto hat keine Berechtigung für Online-Geräuschsuchen.</p> : null}
      </div>
      {save.error ? <ErrorBox error={save.error} compact /> : null}
      {kind.error ? <ErrorBox error={kind.error} compact /> : null}
      {revoke.error ? <ErrorBox error={revoke.error} compact /> : null}
      <ConfirmDialog
        open={askOnline}
        onOpenChange={setAskOnline}
        title="Online-Geräuschsuche freigeben?"
        confirmLabel="Freigeben"
        testId="confirm-online"
        onConfirm={async () => {
          await soundApi.grantOnline(projectId)
          refresh()
          toast.success('Online-Suche für dieses Projekt freigegeben')
        }}
      >
        <p>{o.transfer_notice}</p>
        <p className="mt-2 text-muted">Die Freigabe gilt nur für dieses Projekt und kann jederzeit widerrufen werden.</p>
      </ConfirmDialog>
    </section>
  )
}
