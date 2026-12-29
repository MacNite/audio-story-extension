import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Ban, ShieldAlert, ShieldCheck, ShieldOff, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Source, Speaker, Voice } from '../../../api/types'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../../components/ui/Field'
import { useToast } from '../../../components/ui/Toast'
import { formatDateTime } from '../../../lib/format'
import { DELETE_LIMITS, describeDeletion, REFERENCE_DELETE_SCOPE } from './voiceLogic'

/** Dialog zur Berechtigung: exakter Text vom Server, Umfang, ausdrückliche Bestätigung oder Ablehnung. */
export function ConsentDialog({
  projectId,
  open,
  onOpenChange,
  voice,
  statement,
  speakers,
  sources,
  projectTitle,
  defaultSpeakerId,
  onRefuse,
}: {
  projectId: string
  open: boolean
  onOpenChange: (o: boolean) => void
  voice: Voice
  statement: string
  speakers: Speaker[]
  sources: Source[]
  projectTitle: string
  defaultSpeakerId?: string | null
  onRefuse: () => void
}) {
  const qc = useQueryClient()
  const [scope, setScope] = useState(`Privates Hörspielprojekt „${projectTitle}“, nicht öffentlich`)
  const [speakerId, setSpeakerId] = useState((speakers.some((s) => s.id === defaultSpeakerId) ? defaultSpeakerId : speakers[0]?.id) ?? '')
  const [agree, setAgree] = useState(false)
  const give = useMutation({
    mutationFn: () =>
      voiceApi.consent(voice.id, {
        statement,
        scope: scope.trim(),
        speaker_id: speakerId || null,
        // Quellen leitet der Server aus dem Sprecher ab (alle Quellen, in denen diese Person vorkommt)
      }),
    onSuccess: () => {
      setAgree(false)
      void qc.invalidateQueries({ queryKey: qk.voices(projectId) })
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
      onOpenChange(false)
    },
  })
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Berechtigung zur Stimmnachbildung"
      description={`Für die Referenzstimme „${voice.name}“ wird eine echte Stimme aus deinen Hörproben nachgebildet. Das ist nur mit Berechtigung erlaubt.`}
      size="lg"
      testId="consent-dialog"
      footer={
        <>
          <Button
            variant="ghost"
            icon={<Ban className="size-4" aria-hidden />}
            onClick={() => {
              setAgree(false)
              onRefuse()
              onOpenChange(false)
            }}
          >
            Ablehnen
          </Button>
          <Button variant="primary" disabled={!agree || scope.trim().length < 3} loading={give.isPending} onClick={() => give.mutate()}>
            Berechtigung bestätigen
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <blockquote className="rounded-xl border-l-4 border-accent bg-surface-2 px-4 py-3 text-[0.95rem] leading-relaxed" data-testid="consent-statement">
          {statement}
        </blockquote>
        <Field label="Nutzungsumfang" help="Wofür wird die nachgebildete Stimme verwendet? Wird zusammen mit der Bestätigung gespeichert.">
          {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={scope} onChange={(e) => setScope(e.target.value)} />}
        </Field>
        {speakers.length ? (
          <Field label="Betroffene Stimme (Sprecher)">
            {({ id }) => (
              <Select id={id} value={speakerId} onChange={(e) => setSpeakerId(e.target.value)}>
                {speakers.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} – {sources.find((x) => x.id === s.source_id)?.display_name ?? s.source_name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        ) : null}
        <Checkbox
          checked={agree}
          onCheckedChange={setAgree}
          testId="consent-checkbox"
          label={<span className="font-medium">Ich habe den Text gelesen und bestätige ihn ausdrücklich.</span>}
        />
        {give.error ? <ErrorBox error={give.error} compact /> : null}
      </div>
    </Dialog>
  )
}

/** Gespeicherte Berechtigung anzeigen, widerrufen, Referenzdaten löschen. */
export function ConsentPanel({
  projectId,
  voice,
  statement,
  speakers,
  sources,
  projectTitle,
  defaultSpeakerId,
  referenceOnly = false,
}: {
  projectId: string
  voice: Voice
  statement: string
  speakers: Speaker[]
  sources: Source[]
  projectTitle: string
  /** Person der vorgeschlagenen Hörprobe */
  defaultSpeakerId?: string | null
  /** Rolle mit Hörproben: Design- und Standardstimmen sind keine Alternative */
  referenceOnly?: boolean
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [refused, setRefused] = useState(false)
  const [revokeAsk, setRevokeAsk] = useState(false)
  const [deleteAsk, setDeleteAsk] = useState(false)
  const active = voice.consents.filter((c) => !c.revoked_at)
  const revoked = voice.consents.filter((c) => c.revoked_at)
  const current = active[active.length - 1]
  const hasRefData = voice.versions.some((v) => v.has_ref_audio)
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['p', projectId] })
  }
  const nameOf = (sid: string) => sources.find((s) => s.id === sid)?.display_name ?? 'Quelle'

  return (
    <section className="space-y-3" aria-label="Berechtigung" data-testid="consent-panel">
      {current ? (
        <div className="rounded-xl border border-success/40 bg-success-soft px-4 py-3 text-sm" data-testid="consent-active">
          <div className="flex flex-wrap items-center gap-2">
            <ShieldCheck className="size-4 text-success" aria-hidden />
            <p className="flex-1 font-semibold text-success">Berechtigung bestätigt</p>
            <Button size="sm" variant="danger" icon={<ShieldOff className="size-3.5" aria-hidden />} onClick={() => setRevokeAsk(true)}>
              Berechtigung widerrufen
            </Button>
          </div>
          <dl className="mt-2 grid gap-x-6 gap-y-1 text-fg/90 sm:grid-cols-[auto_1fr]">
            <dt className="text-muted">Umfang</dt>
            <dd>{current.scope}</dd>
            <dt className="text-muted">Bestätigt</dt>
            <dd>
              {formatDateTime(current.confirmed_at)} von {current.confirmed_by}
            </dd>
            {current.source_ids.length ? (
              <>
                <dt className="text-muted">Quelle</dt>
                <dd>{current.source_ids.map(nameOf).join(', ')}</dd>
              </>
            ) : null}
            {current.speaker_id ? (
              <>
                <dt className="text-muted">Sprecher</dt>
                <dd>{speakers.find((s) => s.id === current.speaker_id)?.name ?? '–'}</dd>
              </>
            ) : null}
          </dl>
          <details className="mt-2 text-xs text-muted">
            <summary className="cursor-pointer">Bestätigter Text</summary>
            <p className="mt-1">{current.statement}</p>
          </details>
        </div>
      ) : voice.locked && voice.consents.length ? (
        <div className="rounded-xl border border-danger/40 bg-danger-soft px-4 py-3 text-sm" data-testid="consent-revoked">
          <div className="flex flex-wrap items-center gap-2">
            <ShieldAlert className="size-4 text-danger" aria-hidden />
            <p className="flex-1 font-semibold text-danger">Gesperrt – Berechtigung widerrufen</p>
          </div>
          <p className="mt-1 text-fg/90">
            Mit dieser Stimme wird nichts mehr synthetisiert. Bestehende Produktionen, die sie nutzen, sind veraltet.
            {hasRefData ? ' Du kannst die Referenzdaten und alle daraus erzeugten Synthesen jetzt endgültig löschen.' : ' Die Referenzdaten sind gelöscht.'}
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {hasRefData ? (
              <Button size="sm" variant="danger" icon={<Trash2 className="size-3.5" aria-hidden />} onClick={() => setDeleteAsk(true)}>
                Referenzdaten löschen
              </Button>
            ) : null}
            <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
              Berechtigung neu bestätigen
            </Button>
          </div>
        </div>
      ) : refused ? (
        <Notice tone="danger" icon={<Ban className="size-4" aria-hidden />} title="Berechtigung abgelehnt – Synthese gesperrt">
          <div data-testid="consent-refused">
            Ohne ausdrückliche Berechtigung wird diese Referenzstimme nicht nachgebildet.{' '}
            {referenceOnly
              ? 'Die Rolle bleibt so lange ohne Stimme. Bestätige die Berechtigung später oder ordne der Rolle in Schritt 3 einen anderen Sprecher zu.'
              : 'Wähle für die Rolle eine beschriebene oder eine Standardstimme – oder bestätige die Berechtigung später.'}
            <div className="mt-2">
              <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
                Doch bestätigen …
              </Button>
            </div>
          </div>
        </Notice>
      ) : (
        <Notice
          tone="warning"
          icon={<ShieldAlert className="size-4" aria-hidden />}
          title="Berechtigung erforderlich"
          action={
            <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
              Berechtigung prüfen …
            </Button>
          }
        >
          Bevor eine echte Stimme nachgebildet wird, musst du bestätigen, dass du dazu berechtigt bist.
        </Notice>
      )}
      {revoked.length ? (
        <p className="text-xs text-subtle">
          Frühere Berechtigungen:{' '}
          {revoked.map((c) => (
            <Badge key={c.id} className="mr-1">
              {formatDateTime(c.confirmed_at)} – widerrufen {formatDateTime(c.revoked_at)}
            </Badge>
          ))}
        </p>
      ) : null}

      <ConsentDialog
        projectId={projectId}
        open={open}
        onOpenChange={setOpen}
        voice={voice}
        statement={statement}
        speakers={speakers}
        sources={sources}
        projectTitle={projectTitle}
        defaultSpeakerId={defaultSpeakerId}
        onRefuse={() => setRefused(true)}
      />
      <ConfirmDialog
        open={revokeAsk}
        onOpenChange={setRevokeAsk}
        title="Berechtigung widerrufen?"
        confirmLabel="Widerrufen und sperren"
        danger
        testId="revoke-dialog"
        onConfirm={async () => {
          await voiceApi.revoke(voice.id)
          refresh()
          toast.info('Berechtigung widerrufen', 'Die Stimme ist gesperrt.')
        }}
      >
        <p>
          Die Stimme „{voice.name}“ wird sofort gesperrt: keine Testsätze, keine Produktion. Bereits erzeugte Hörbücher, die sie nutzen, werden
          als veraltet markiert. Anschließend kannst du die Referenzdaten löschen.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={deleteAsk}
        onOpenChange={setDeleteAsk}
        title="Referenzdaten endgültig löschen?"
        confirmLabel="Endgültig löschen"
        danger
        testId="delete-reference-dialog"
        onConfirm={async () => {
          const r = await voiceApi.deleteReference(voice.id)
          refresh()
          toast.success('Referenzdaten gelöscht', describeDeletion(r))
        }}
      >
        <p>{REFERENCE_DELETE_SCOPE}</p>
        <p className="mt-2 text-sm text-muted">{DELETE_LIMITS}</p>
      </ConfirmDialog>
    </section>
  )
}
