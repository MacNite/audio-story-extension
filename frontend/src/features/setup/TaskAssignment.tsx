/**
 * Einrichtung → Aufgabenzuordnung: welche Verbindung und welches Modell je Text-Aufgabe.
 *
 * Desktop: Tabelle; Mobil: beschriftete Formulare. „Für alle übernehmen“ und Vorlagen zeigen erst eine
 * Vorschau und speichern nur nach aktiver Bestätigung. Nichts davon erteilt eine Freigabe für Projektdaten.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Cloud, HardDrive, LayoutTemplate, ListRestart, Save, Wand2 } from 'lucide-react'
import { useState } from 'react'
import {
  ORIGIN_LABEL,
  targetLabel,
  textaiApi,
  type ChangePreview,
  type GlobalTask,
  type Overview,
  type TargetBrief,
} from '../../api/textai'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Dialog } from '../../components/ui/Dialog'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../components/ui/Field'
import { useToast } from '../../components/ui/Toast'
import { useMediaQuery } from '../../hooks/useMediaQuery'
import { cn } from '../../lib/cn'
import { LEVEL_LABEL, profileOptionLabel } from './textaiLabels'

function useInvalidate() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: ['textai'] })
    void qc.invalidateQueries({ queryKey: ['p'] })
  }
}

function briefLabel(b: TargetBrief): string {
  return targetLabel({ locality: b.locality, profile_name: b.profile_name, model: b.model })
}

// ----------------------------------------------------------------------------- Zeileneditor
interface RowState {
  profile_id: string
  model: string
  fallback_enabled: boolean
  fallback_profile_id: string
  fallback_model: string
}

function initial(t: GlobalTask): RowState {
  return {
    profile_id: t.profile_id ?? '',
    model: t.model ?? '',
    fallback_enabled: !!t.fallback_enabled,
    fallback_profile_id: t.fallback_profile_id ?? '',
    fallback_model: t.fallback_model ?? '',
  }
}

function same(a: RowState, b: RowState): boolean {
  return (Object.keys(a) as (keyof RowState)[]).every((k) => a[k] === b[k])
}

function TaskEditor({ t, ov, layout }: { t: GlobalTask; ov: Overview; layout: 'row' | 'card' }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const base = initial(t)
  const [s, setS] = useState<RowState>(base)
  const dirty = !same(s, base)
  const isDefault = t.task === '_default'
  const locals = ov.profiles.filter((p) => p.locality === 'local')
  const chosen = ov.profiles.find((p) => p.id === s.profile_id)
  const save = useMutation({
    mutationFn: () =>
      textaiApi.putTask(t.task, {
        profile_id: s.profile_id || null,
        model: s.model.trim() || null,
        // null = erben; nur bei bewusster Änderung auf an/aus setzen
        fallback_enabled: s.fallback_enabled ? true : t.fallback_enabled === null ? null : false,
        fallback_profile_id: s.fallback_enabled ? s.fallback_profile_id || null : null,
        fallback_model: s.fallback_enabled ? s.fallback_model.trim() || null : null,
      }),
    onSuccess: () => {
      toast.success('Zuordnung gespeichert', t.label)
      invalidate()
    },
  })
  const eff = t.effective
  const profileSelect = (id?: string) => (
    <Select
      id={id}
      aria-label={id ? undefined : `Verbindung für ${t.label}`}
      value={s.profile_id}
      onChange={(e) => setS({ ...s, profile_id: e.target.value })}
      data-testid="task-profile"
    >
      <option value="">{isDefault ? '– keine –' : 'Vom Standard übernehmen'}</option>
      {ov.profiles.map((p) => (
        <option key={p.id} value={p.id} disabled={ov.mode === 'local' && p.locality === 'external'}>
          {profileOptionLabel(p)}
        </option>
      ))}
    </Select>
  )
  const modelInput = (id?: string) => (
    <Input
      id={id}
      aria-label={id ? undefined : `Modell für ${t.label}`}
      value={s.model}
      // Wirksames (ggf. geerbtes) Modell zeigen, solange die gespeicherte Verbindung gewählt ist
      placeholder={
        (s.profile_id === base.profile_id && eff?.model) ||
        chosen?.default_model ||
        (isDefault ? 'Standardmodell der Verbindung' : 'erben')
      }
      onChange={(e) => setS({ ...s, model: e.target.value })}
      data-testid="task-model"
    />
  )
  const fallback = (
    <div className="space-y-1.5">
      <Checkbox
        checked={s.fallback_enabled}
        onCheckedChange={(v) => setS({ ...s, fallback_enabled: v, fallback_profile_id: v ? s.fallback_profile_id || locals[0]?.id || '' : s.fallback_profile_id })}
        label="Lokaler Ersatz bei Ausfall"
        disabled={!locals.length}
        testId="task-fallback"
      />
      {s.fallback_enabled ? (
        <div className="flex flex-wrap gap-1.5">
          <Select aria-label={`Lokale Ersatzverbindung für ${t.label}`} className="min-w-[9rem] flex-1" value={s.fallback_profile_id} onChange={(e) => setS({ ...s, fallback_profile_id: e.target.value })}>
            {locals.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </Select>
          <Input aria-label={`Ersatzmodell für ${t.label}`} className="min-w-[8rem] flex-1" placeholder="lokales Modell" value={s.fallback_model} onChange={(e) => setS({ ...s, fallback_model: e.target.value })} />
        </div>
      ) : null}
    </div>
  )
  const status = isDefault ? (
    <span className="text-xs text-muted">gilt für alle Aufgaben ohne eigene Zuordnung</span>
  ) : eff ? (
    <span className="flex flex-col gap-0.5 text-xs" data-testid="task-status" data-usable={eff.usable}>
      <span className="flex items-center gap-1">
        {eff.locality === 'external' ? <Cloud className="size-3.5" aria-hidden /> : eff.locality ? <HardDrive className="size-3.5" aria-hidden /> : null}
        {targetLabel(eff)}
      </span>
      <span className="text-subtle">Herkunft: {ORIGIN_LABEL[eff.origin] ?? eff.origin}</span>
      {eff.usable ? <Badge tone="success">Bereit</Badge> : <Badge tone="warning" wrap>{eff.blocked_reason ?? 'Nicht zugeordnet'}</Badge>}
    </span>
  ) : null
  const saveBtn = (
    <Button size="sm" variant={dirty ? 'primary' : 'secondary'} disabled={!dirty} loading={save.isPending} icon={<Save className="size-3.5" aria-hidden />} onClick={() => save.mutate()} data-testid="task-save">
      Speichern
    </Button>
  )
  const scope = t.level !== null ? LEVEL_LABEL[t.level] : '–'
  if (layout === 'row') {
    return (
      <tr className="align-top" data-testid="task-row" data-task={t.task}>
        <th scope="row" className="py-3 pr-3 text-left text-sm font-semibold">
          {t.label}
          {save.error ? <ErrorBox error={save.error} compact className="mt-2 font-normal" /> : null}
        </th>
        <td className="py-3 pr-3">{profileSelect()}</td>
        <td className="py-3 pr-3">{modelInput()}</td>
        <td className="py-3 pr-3 text-xs text-muted">{scope}</td>
        <td className="py-3 pr-3">{fallback}</td>
        <td className="py-3 pr-3">{status}</td>
        <td className="py-3">{saveBtn}</td>
      </tr>
    )
  }
  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" aria-label={t.label} data-testid="task-row" data-task={t.task}>
      <h3 className="font-semibold">{t.label}</h3>
      <Field label="Verbindung">{({ id }) => profileSelect(id)}</Field>
      <Field label="Modell">{({ id }) => modelInput(id)}</Field>
      <p className="text-xs text-muted">
        <span className="font-medium text-fg/90">Benötigter Datenumfang:</span> {scope}
      </p>
      {fallback}
      <div>{status}</div>
      {saveBtn}
      {save.error ? <ErrorBox error={save.error} compact /> : null}
    </section>
  )
}

// ----------------------------------------------------------------------------- Vorschau-Dialog
function ChangePreviewDialog({
  title,
  preview,
  onApply,
  onClose,
  applying,
  error,
}: {
  title: string
  preview: ChangePreview
  onApply: () => void
  onClose: () => void
  applying: boolean
  error: unknown
}) {
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={title}
      description="Vorschau – noch nichts gespeichert."
      size="lg"
      testId="change-preview"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button loading={applying} onClick={onApply} data-testid="change-apply">
            Speichern
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="hw-scroll overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted">
                <th scope="col" className="py-1 pr-3 font-medium">Aufgabe</th>
                <th scope="col" className="py-1 pr-3 font-medium">Bisher</th>
                <th scope="col" className="py-1 font-medium">Neu</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {preview.changes.map((c) => {
                const changed = briefLabel(c.before) !== briefLabel(c.after)
                return (
                  <tr key={c.task} data-testid="change-row" data-task={c.task}>
                    <th scope="row" className="py-2 pr-3 text-left font-medium">{c.label}</th>
                    <td className="py-2 pr-3 text-muted">{briefLabel(c.before)}</td>
                    <td className={cn('py-2', changed && 'font-semibold')}>
                      {briefLabel(c.after)}
                      {c.after.locality === 'external' ? <Badge tone="warning" className="ml-2">extern</Badge> : null}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        {preview.warning ? <Notice tone="warning">{preview.warning}</Notice> : null}
        <Notice tone="info">
          {preview.note ?? 'Zuordnungen erteilen keine Freigabe für Projektdaten.'} Vor der ersten externen Übertragung je Projekt erscheint
          immer die Übertragungsvorschau.
        </Notice>
        {error ? <ErrorBox error={error} compact /> : null}
      </div>
    </Dialog>
  )
}

// ----------------------------------------------------------------------------- Abschnitt
export function TaskAssignment({ ov }: { ov: Overview }) {
  const toast = useToast()
  const invalidate = useInvalidate()
  const isMd = useMediaQuery('(min-width: 900px)')
  const usable = ov.profiles.filter((p) => p.enabled)
  const [allProfile, setAllProfile] = useState(usable[0]?.id ?? '')
  const [allModel, setAllModel] = useState('')
  const [tpl, setTpl] = useState<string>('hybrid')
  const [tplProfile, setTplProfile] = useState(usable.find((p) => p.locality === 'external')?.id ?? '')
  const [tplModel, setTplModel] = useState('')
  const [preview, setPreview] = useState<{ kind: 'all' | 'template'; data: ChangePreview } | null>(null)
  const [confirmReset, setConfirmReset] = useState(false)
  const previewAll = useMutation({
    mutationFn: () => textaiApi.applyAll(allProfile, allModel.trim() || null, false),
    onSuccess: (d) => setPreview({ kind: 'all', data: d }),
  })
  const previewTpl = useMutation({
    mutationFn: () => textaiApi.template(tpl, { profile_id: tpl === 'local' ? null : tplProfile || null, model: tplModel.trim() || null, apply: false }),
    onSuccess: (d) => setPreview({ kind: 'template', data: d }),
  })
  const apply = useMutation({
    mutationFn: () =>
      preview?.kind === 'all'
        ? textaiApi.applyAll(allProfile, allModel.trim() || null, true)
        : textaiApi.template(tpl, { profile_id: tpl === 'local' ? null : tplProfile || null, model: tplModel.trim() || null, apply: true }),
    onSuccess: () => {
      toast.success('Zuordnung gespeichert', 'Freigaben für Projektdaten sind davon nicht betroffen.')
      setPreview(null)
      invalidate()
    },
  })
  const tasks = ov.tasks
  // Schlüssel neu setzen, wenn sich der Serverstand ändert (Editor-Zustand zurücksetzen)
  const rowKey = (t: GlobalTask) => `${t.task}|${t.profile_id}|${t.model}|${t.fallback_enabled}|${t.fallback_profile_id}|${t.fallback_model}`
  const externalProfiles = usable.filter((p) => p.locality === 'external')
  return (
    <section className="hw-card space-y-5 p-5" aria-labelledby="ki-aufgaben-title" data-testid="task-assignment">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="ki-aufgaben-title" className="flex flex-1 items-center gap-2 font-display text-xl font-semibold">
          <Wand2 className="size-5 text-accent-text" aria-hidden /> Aufgabenzuordnung
        </h2>
        <Button variant="ghost" icon={<ListRestart className="size-4" aria-hidden />} onClick={() => setConfirmReset(true)} data-testid="tasks-reset">
          Auf Standard zurücksetzen
        </Button>
      </div>
      <p className="text-sm text-muted">
        Jede Aufgabe nutzt ihre eigene Zuordnung, sonst den globalen Standard. Projekte können einzelne Werte überschreiben (Projekt →
        KI-Einstellungen), die Betriebsart „Nur lokal“ aber nicht aufheben.
      </p>

      {/* Vorlagen */}
      <div className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="templates">
        <p className="flex items-center gap-2 font-semibold">
          <LayoutTemplate className="size-4" aria-hidden /> Vorlage anwenden
        </p>
        <div className="grid gap-3 md:grid-cols-[1fr_1fr_1fr_auto] md:items-end">
          <Field label="Vorlage">
            {({ id }) => (
              <Select id={id} value={tpl} onChange={(e) => setTpl(e.target.value)} data-testid="template-select">
                {ov.templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {tpl !== 'local' ? (
            <>
              <Field label="Externe Verbindung">
                {({ id }) => (
                  <Select id={id} value={tplProfile} onChange={(e) => setTplProfile(e.target.value)} data-testid="template-profile">
                    <option value="">– wählen –</option>
                    {externalProfiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="Modell (optional)">
                {({ id }) => <Input id={id} value={tplModel} onChange={(e) => setTplModel(e.target.value)} placeholder="Standardmodell der Verbindung" data-testid="template-model" />}
              </Field>
            </>
          ) : (
            <p className="text-xs text-muted md:col-span-2">Alle sechs Aufgaben gehen an die erste lokale Verbindung.</p>
          )}
          <Button variant="secondary" loading={previewTpl.isPending} disabled={tpl !== 'local' && !tplProfile} onClick={() => previewTpl.mutate()} data-testid="template-preview">
            Vorschau
          </Button>
        </div>
        <p className="text-xs text-muted">
          „Lokal analysieren, extern schreiben“: Rollen, Kapitel und Serienbibel bleiben lokal; Handlung, Szenen und Überarbeitung gehen an die
          gewählte Verbindung. Vorlagen erteilen nie eine Freigabe.
        </p>
        {previewTpl.error ? <ErrorBox error={previewTpl.error} compact /> : null}
      </div>

      {/* Für alle übernehmen */}
      <div className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="apply-all">
        <p className="font-semibold">Für alle übernehmen</p>
        <div className="grid gap-3 md:grid-cols-[1fr_1fr_auto] md:items-end">
          <Field label="Verbindung">
            {({ id }) => (
              <Select id={id} value={allProfile} onChange={(e) => setAllProfile(e.target.value)} data-testid="apply-all-profile">
                {usable.map((p) => (
                  <option key={p.id} value={p.id} disabled={ov.mode === 'local' && p.locality === 'external'}>
                    {profileOptionLabel(p)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Modell (optional)">
            {({ id }) => <Input id={id} value={allModel} onChange={(e) => setAllModel(e.target.value)} placeholder="Standardmodell der Verbindung" />}
          </Field>
          <Button variant="secondary" disabled={!allProfile} loading={previewAll.isPending} onClick={() => previewAll.mutate()} data-testid="apply-all-preview">
            Vorschau
          </Button>
        </div>
        {previewAll.error ? <ErrorBox error={previewAll.error} compact /> : null}
      </div>

      {/* Tabelle / Formulare */}
      {isMd ? (
        <div className="hw-scroll overflow-x-auto">
          <table className="w-full min-w-[920px] text-sm" data-testid="task-table">
            <caption className="sr-only">Zuordnung der Text-Aufgaben</caption>
            <thead>
              <tr className="border-b border-line text-left text-xs text-muted">
                <th scope="col" className="py-2 pr-3 font-medium">Aufgabe</th>
                <th scope="col" className="py-2 pr-3 font-medium">Verbindung</th>
                <th scope="col" className="py-2 pr-3 font-medium">Modell</th>
                <th scope="col" className="py-2 pr-3 font-medium">Datenumfang</th>
                <th scope="col" className="py-2 pr-3 font-medium">Lokaler Ersatz</th>
                <th scope="col" className="py-2 pr-3 font-medium">Status</th>
                <th scope="col" className="py-2 font-medium"><span className="sr-only">Aktion</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {tasks.map((t) => (
                <TaskEditor key={rowKey(t)} t={t} ov={ov} layout="row" />
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="space-y-3">
          {tasks.map((t) => (
            <TaskEditor key={rowKey(t)} t={t} ov={ov} layout="card" />
          ))}
        </div>
      )}
      <p className="text-xs text-muted">
        Ein lokaler Ersatz ist standardmäßig aus. Er greift nur bei Ausfall bzw. Nichterreichbarkeit und nur mit einem konkret gewählten
        lokalen Modell – nie von lokal nach extern oder zwischen Cloud-Anbietern.
      </p>

      {preview ? (
        <ChangePreviewDialog
          title={preview.kind === 'all' ? 'Für alle übernehmen' : `Vorlage „${preview.data.label ?? ''}“`}
          preview={preview.data}
          applying={apply.isPending}
          error={apply.error}
          onApply={() => apply.mutate()}
          onClose={() => {
            setPreview(null)
            apply.reset()
          }}
        />
      ) : null}
      <ConfirmDialog
        open={confirmReset}
        onOpenChange={setConfirmReset}
        title="Auf Standard zurücksetzen?"
        confirmLabel="Zurücksetzen"
        onConfirm={async () => {
          await textaiApi.resetTasks()
          toast.success('Aufgaben erben wieder den globalen Standard')
          invalidate()
        }}
        testId="tasks-reset-dialog"
      >
        Alle sechs Aufgaben verlieren ihre eigene Zuordnung und nutzen danach die Zeile „Standard für alle Aufgaben“. Projekt-Einstellungen
        bleiben unverändert.
      </ConfirmDialog>
    </section>
  )
}
