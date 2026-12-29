import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FileText, FileUp, LayoutTemplate, ScrollText } from 'lucide-react'
import { useRef, useState } from 'react'
import { errorCode } from '../../../api/client'
import { scriptApi } from '../../../api/endpoints'
import type { Role, RolePolicySummary, ScriptVersionDetail, TemplateSettings } from '../../../api/types'
import { Button } from '../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Segmented, Textarea } from '../../../components/ui/Field'
import { formatNumber } from '../../../lib/format'
import { RoleLimitNote } from './RoleLimit'

type Mode = 'template' | 'import' | 'transcript'

const MAX_IMPORT = 2_000_000

export function NewVersionForm({
  projectId,
  roles,
  policy,
  onCreated,
  onCancel,
}: {
  projectId: string
  roles: Role[]
  policy?: RolePolicySummary
  onCreated: (v: ScriptVersionDetail) => void
  onCancel?: () => void
}) {
  const qc = useQueryClient()
  const strict = !!policy?.existing_roles_only
  // Eingeschränkt sind nur bestätigte Rollen wählbar
  const choices = strict ? roles.filter((r) => policy.allowed.some((a) => a.id === r.id)) : roles
  const [mode, setMode] = useState<Mode>('template')
  const [title, setTitle] = useState('Fortsetzung')
  const [s, setS] = useState<TemplateSettings>({
    plot: '',
    questions: '',
    audience: 'Erwachsene',
    perspective: 'Erzähler in der dritten Person',
    tone: '',
    target_minutes: 20,
    chapters: 2,
    roles: roles.map((r) => r.name),
  })
  const [text, setText] = useState('')
  const [fileError, setFileError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const chosenRoles = () => {
    const picked = choices.map((r) => r.name).filter((n) => (s.roles ?? []).includes(n))
    // Alle gewählt = keine Einschränkung der Auswahl: später bestätigte Rollen gehören dann automatisch dazu
    return strict && picked.length === choices.length ? [] : picked
  }
  const create = useMutation({
    mutationFn: (unclearToNarrator: boolean) =>
      scriptApi.create(projectId, {
        mode,
        title: title.trim() || 'Fortsetzung',
        settings: mode === 'template' ? { ...s, roles: chosenRoles() } : {},
        text: mode === 'import' ? text : undefined,
        ...(unclearToNarrator ? { unclear_to_narrator: true } : {}),
      }),
    onSuccess: (v) => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      onCreated(v)
    },
  })
  const set = <K extends keyof TemplateSettings>(k: K, v: TemplateSettings[K]) => setS((prev) => ({ ...prev, [k]: v }))

  const readFile = async (f: File) => {
    setFileError(null)
    if (!/\.(txt|md|text)$/i.test(f.name) && f.type && !f.type.startsWith('text/')) {
      setFileError('Bitte eine Textdatei (.txt) wählen.')
      return
    }
    if (f.size > MAX_IMPORT * 2) {
      setFileError('Die Datei ist zu groß (max. 2 MB Text).')
      return
    }
    const content = await f.text()
    setText(content)
    if (title === 'Fortsetzung') setTitle(f.name.replace(/\.[^.]+$/, ''))
  }

  const valid = mode !== 'import' || (text.trim().length > 0 && text.length <= MAX_IMPORT)
  return (
    <section className="hw-card space-y-5 p-5" aria-labelledby="new-version-title" data-testid="new-version-form">
      <div>
        <h2 id="new-version-title" className="font-display text-xl font-semibold">
          Neue Skriptfassung
        </h2>
        <p className="text-sm text-muted">Wähle, wie die Fassung entsteht. Du kannst danach jeden Block bearbeiten.</p>
      </div>
      <RoleLimitNote projectId={projectId} />
      <Segmented<Mode>
        label="Art der neuen Fassung"
        value={mode}
        onChange={setMode}
        options={[
          { value: 'template', label: 'Aus Vorlage' },
          { value: 'import', label: 'Manuskript importieren' },
          { value: 'transcript', label: 'Aus Transkripten' },
        ]}
      />
      <Field label="Titel">{({ id }) => <Input id={id} value={title} onChange={(e) => setTitle(e.target.value)} />}</Field>

      {mode === 'template' ? (
        <div className="space-y-4">
          <p className="flex items-start gap-2 text-sm text-muted">
            <LayoutTemplate className="mt-0.5 size-4 shrink-0" aria-hidden /> Die Text-KI (Ziel je Aufgabe unter Projekt → KI-Einstellungen) schreibt anhand der Serienbibel
            zuerst einen Handlungsplan und danach Szene für Szene.
          </p>
          <Field label="Handlung der Fortsetzung" help="Was soll passieren? Stichpunkte reichen.">
            {({ id, describedBy }) => (
              <Textarea id={id} aria-describedby={describedBy} value={s.plot} onChange={(e) => set('plot', e.target.value)} rows={4} data-testid="template-plot" />
            )}
          </Field>
          <Field label="Offene Fragen, die beantwortet werden sollen">
            {({ id }) => <Textarea id={id} value={s.questions} onChange={(e) => set('questions', e.target.value)} rows={2} />}
          </Field>
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Zielgruppe">{({ id }) => <Input id={id} value={s.audience} onChange={(e) => set('audience', e.target.value)} />}</Field>
            <Field label="Perspektive">{({ id }) => <Input id={id} value={s.perspective} onChange={(e) => set('perspective', e.target.value)} />}</Field>
            <Field label="Ton">{({ id }) => <Input id={id} value={s.tone} placeholder="z. B. ruhig, geheimnisvoll" onChange={(e) => set('tone', e.target.value)} />}</Field>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Ziellänge (Minuten)">
              {({ id }) => (
                <Input id={id} type="number" min={1} max={600} value={s.target_minutes ?? ''} onChange={(e) => set('target_minutes', Number(e.target.value) || undefined)} />
              )}
            </Field>
            <Field label="Kapitel">
              {({ id }) => <Input id={id} type="number" min={1} max={60} value={s.chapters ?? ''} onChange={(e) => set('chapters', Number(e.target.value) || undefined)} />}
            </Field>
          </div>
          {choices.length ? (
            <fieldset data-testid="template-roles">
              <legend className="hw-label">{strict ? 'Zugelassene Rollen dieser Fassung' : 'Rollen, die vorkommen sollen'}</legend>
              <div className="flex flex-wrap gap-x-4 gap-y-2">
                {choices.map((r) => (
                  <Checkbox
                    key={r.id}
                    checked={(s.roles ?? []).includes(r.name)}
                    onCheckedChange={(v) => set('roles', v ? [...(s.roles ?? []), r.name] : (s.roles ?? []).filter((x) => x !== r.name))}
                    label={r.name}
                  />
                ))}
              </div>
              {strict ? <p className="mt-1.5 text-xs text-muted">Nicht gewählte Rollen kommen nicht vor. Ohne Auswahl sind alle bestätigten Rollen zugelassen.</p> : null}
            </fieldset>
          ) : null}
        </div>
      ) : null}

      {mode === 'import' ? (
        <div className="space-y-3">
          <p className="flex items-start gap-2 text-sm text-muted">
            <FileText className="mt-0.5 size-4 shrink-0" aria-hidden /> Format: „Name: gesprochener Text“ je Zeile, Absätze ohne Namen spricht
            der Erzähler, Kapitel beginnen mit „# Titel“, Regieanweisungen stehen in [eckigen Klammern] oder als „(Regie: …)“.{' '}
            {strict ? 'Unbekannte Namen werden abgelehnt – lege fehlende Rollen vorher in Schritt 3 an.' : 'Unbekannte Namen werden als neue Rollen angelegt.'}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" icon={<FileUp className="size-3.5" aria-hidden />} onClick={() => fileRef.current?.click()}>
              Textdatei wählen …
            </Button>
            <input
              ref={fileRef}
              type="file"
              accept=".txt,.md,text/plain"
              className="hidden"
              aria-label="Manuskript-Datei wählen"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) void readFile(f)
                e.target.value = ''
              }}
            />
            <span className="text-xs text-subtle">Die Datei wird nur im Browser gelesen.</span>
          </div>
          {fileError ? <p className="text-xs text-danger">{fileError}</p> : null}
          <Field label="Manuskript">
            {({ id }) => <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} rows={10} className="font-mono text-sm" />}
          </Field>
          <p className="text-xs text-subtle">
            {formatNumber(text.length)} Zeichen{text.length > MAX_IMPORT ? ' – zu lang (max. 2 Mio.)' : ''}
          </p>
        </div>
      ) : null}

      {mode === 'transcript' ? (
        <p className="flex items-start gap-2 text-sm text-muted">
          <ScrollText className="mt-0.5 size-4 shrink-0" aria-hidden /> Übernimmt die freigegebenen Transkripte als Skript – mit Rollen aus Schritt 3.
          Nützlich, um vorhandene Szenen neu zu vertonen oder als Ausgangspunkt.
        </p>
      ) : null}

      {errorCode(create.error) === 'unclear_roles' ? (
        <Notice
          tone="warning"
          title="Rollen nicht eindeutig"
          testId="unclear-roles"
          action={
            <Button size="sm" loading={create.isPending} onClick={() => create.mutate(true)}>
              Diese Stellen dem Erzähler geben
            </Button>
          }
        >
          {create.error?.message} Du kannst sie in Schritt 3 unter „Zeitleiste & Editor“ zuordnen (Filter „Ohne Rolle“) und danach erneut importieren.
        </Notice>
      ) : create.error ? (
        <ErrorBox error={create.error} />
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        {onCancel ? (
          <Button variant="ghost" onClick={onCancel}>
            Abbrechen
          </Button>
        ) : null}
        <Button variant="primary" disabled={!valid} loading={create.isPending} onClick={() => create.mutate(false)}>
          Fassung anlegen
        </Button>
      </div>
    </section>
  )
}
