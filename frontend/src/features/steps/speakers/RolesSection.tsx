import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, MessageSquareQuote, Plus, Sparkles, Trash2, UserRound, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Job, Role, Speaker } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { AiTargetLine } from '../../../components/textai/AiStart'
import { useAiStart } from '../../../components/textai/useAiStart'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Segmented, Textarea } from '../../../components/ui/Field'
import { isActive } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { cn } from '../../../lib/cn'
import { EVIDENCE_LABEL, supportLabel } from './speakerLogic'

const KIND_OPTIONS = [
  { value: 'character' as const, label: 'Figur' },
  { value: 'narrator' as const, label: 'Erzähler' },
]

function useAutosaveText(initial: string, save: (v: string) => Promise<void>) {
  const [value, setValue] = useState(initial)
  const dirty = useRef(false)
  const timer = useRef<number | null>(null)
  useEffect(() => {
    if (!dirty.current) setValue(initial)
  }, [initial])
  const commit = (v: string) => {
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = null
    dirty.current = false
    if (v.trim() !== initial.trim() && v.trim()) void save(v.trim())
  }
  return {
    value,
    onChange: (v: string) => {
      setValue(v)
      dirty.current = true
      if (timer.current) window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => commit(v), 900)
    },
    onBlur: () => commit(value),
  }
}

function RoleCard({ projectId, role, speakers }: { projectId: string; role: Role; speakers: Speaker[] }) {
  const qc = useQueryClient()
  const save = useSave()
  const [del, setDel] = useState(false)
  const patch = async (body: Parameters<typeof speakerApi.patchRole>[1], key: string) => {
    await save.run(`role:${role.id}:${key}`, async () => {
      await speakerApi.patchRole(role.id, body)
      await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
    })
  }
  const name = useAutosaveText(role.name, (v) => patch({ name: v }, 'name'))
  const desc = useAutosaveText(role.description, (v) => patch({ description: v }, 'desc'))
  const confirm = useMutation({
    mutationFn: () => speakerApi.patchRole(role.id, { confirmed: true }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
    },
  })
  const decide = useMutation({
    mutationFn: (v: { speaker: string; decision: 'accept' | 'reject' }) => speakerApi.decideProposal(role.id, v.speaker, v.decision),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.speakers(projectId) }),
  })
  const pending = !role.confirmed
  return (
    <li
      className={cn('hw-card space-y-3 p-4', pending && 'border-dashed border-accent/60')}
      data-testid="role-card"
      data-role-name={role.name}
      data-confirmed={role.confirmed || undefined}
    >
      <div className="flex flex-wrap items-center gap-2">
        <label className="relative size-6 shrink-0 cursor-pointer overflow-hidden rounded-full ring-2 ring-line" style={{ backgroundColor: role.color }} title="Farbe der Rolle">
          <span className="sr-only">Farbe der Rolle {role.name}</span>
          <input type="color" value={role.color} onChange={(e) => void patch({ color: e.target.value }, 'color')} className="absolute inset-0 cursor-pointer opacity-0" />
        </label>
        <Input
          value={name.value}
          onChange={(e) => name.onChange(e.target.value)}
          onBlur={name.onBlur}
          aria-label="Name der Rolle"
          className="h-9 min-w-[9rem] max-w-[16rem] flex-1 basis-40 py-1 font-semibold"
        />
        <Segmented size="sm" label="Art der Rolle" value={role.kind} options={KIND_OPTIONS} onChange={(v) => void patch({ kind: v }, 'kind')} />
        <div className="flex-1" />
        {pending ? (
          <Badge tone="accent" icon={<Sparkles className="size-3" aria-hidden />}>
            Vorschlag{role.confidence != null ? ` · ${supportLabel(role.confidence).label}` : ''}
          </Badge>
        ) : (
          <Badge tone="success" icon={<Check className="size-3" aria-hidden />}>
            Bestätigt
          </Badge>
        )}
        <IconButton size="sm" label={`Rolle „${role.name}“ löschen`} onClick={() => setDel(true)}>
          <Trash2 className="size-4" aria-hidden />
        </IconButton>
      </div>
      <Textarea
        value={desc.value}
        onChange={(e) => desc.onChange(e.target.value)}
        onBlur={desc.onBlur}
        rows={2}
        placeholder="Kurze Beschreibung der Figur (Alter, Art zu sprechen …)"
        aria-label={`Beschreibung der Rolle ${role.name}`}
        className="min-h-[3rem] text-sm"
      />
      <fieldset>
        <legend className="hw-label">Gesprochen von (Sprecher)</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {speakers.map((s) => (
            <Checkbox
              key={s.id}
              checked={role.speaker_ids.includes(s.id)}
              onCheckedChange={(v) =>
                void patch(
                  { speaker_ids: v ? [...role.speaker_ids, s.id] : role.speaker_ids.filter((x) => x !== s.id) },
                  'speakers',
                )
              }
              label={
                <span className="inline-flex items-center gap-1.5">
                  <span className="size-2.5 rounded-full" style={{ backgroundColor: s.color }} aria-hidden />
                  {s.name} <span className="text-xs text-subtle">({s.source_name})</span>
                </span>
              }
            />
          ))}
          {!speakers.length ? <p className="text-sm text-muted">Noch keine Sprecher erkannt.</p> : null}
        </div>
      </fieldset>
      {role.evidence.length ? (
        <div className="rounded-lg border border-line bg-surface-2 p-3">
          <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-muted">
            <MessageSquareQuote className="size-3.5" aria-hidden /> Belege aus dem Transkript
          </p>
          <ul className="space-y-1 text-sm">
            {role.evidence.slice(0, 4).map((e, i) => (
              <li key={`${e.segment_id}-${i}`} className="text-fg/90">
                <span className="italic">„{e.quote}“</span>
                {e.kind ? <span className="ml-1.5 text-xs text-muted">– {EVIDENCE_LABEL[e.kind]}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {(role.proposals ?? []).map((p) => {
        const s = speakers.find((x) => x.id === p.speaker_id)
        if (!s) return null
        return (
          <div key={p.speaker_id} className="space-y-2 rounded-lg border border-dashed border-accent/60 p-3 text-sm" data-testid="role-proposal">
            <p>
              Vorschlag: Auch <strong>{s.name}</strong> spricht diese Rolle ({supportLabel(p.confidence).label}).
              {p.evidence?.[0] ? <span className="block text-muted italic">„{p.evidence[0].quote}“</span> : null}
            </p>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" loading={decide.isPending} onClick={() => decide.mutate({ speaker: s.id, decision: 'accept' })}>
                Verknüpfen
              </Button>
              <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ speaker: s.id, decision: 'reject' })}>
                Ablehnen
              </Button>
            </div>
          </div>
        )
      })}
      {decide.error ? <ErrorBox error={decide.error} compact /> : null}
      {pending ? (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" icon={<Check className="size-3.5" aria-hidden />} loading={confirm.isPending} onClick={() => confirm.mutate()}>
            Vorschlag übernehmen
          </Button>
          <Button size="sm" variant="ghost" icon={<X className="size-3.5" aria-hidden />} onClick={() => setDel(true)}>
            Verwerfen
          </Button>
        </div>
      ) : null}
      {confirm.error ? <ErrorBox error={confirm.error} compact /> : null}
      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title={`Rolle „${role.name}“ löschen?`}
        confirmLabel="Rolle löschen"
        danger
        onConfirm={async () => {
          await speakerApi.deleteRole(role.id)
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
        }}
      >
        <p>Zuordnungen von Sprechern und Abschnitten zu dieser Rolle werden entfernt. Sprecher und Hörproben bleiben erhalten.</p>
      </ConfirmDialog>
    </li>
  )
}

function NewRoleDialog({ projectId, speakers, open, onOpenChange }: { projectId: string; speakers: Speaker[]; open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [kind, setKind] = useState<'character' | 'narrator'>('character')
  const [desc, setDesc] = useState('')
  const [ids, setIds] = useState<string[]>([])
  const create = useMutation({
    mutationFn: () => speakerApi.createRole(projectId, { name: name.trim(), kind, description: desc, speaker_ids: ids }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      setName('')
      setDesc('')
      setIds([])
      onOpenChange(false)
    },
  })
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Neue Rolle"
      description="Eine Rolle ist eine Figur der Geschichte (oder der Erzähler). Ihr wird in Schritt 4 eine Ausgabestimme zugewiesen."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Abbrechen
          </Button>
          <Button variant="primary" disabled={!name.trim()} loading={create.isPending} onClick={() => create.mutate()}>
            Rolle anlegen
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (name.trim()) create.mutate()
        }}
      >
        <Field label="Name">{({ id }) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} autoFocus />}</Field>
        <div>
          <span className="hw-label">Art</span>
          <Segmented label="Art der Rolle" value={kind} options={KIND_OPTIONS} onChange={setKind} />
        </div>
        <Field label="Beschreibung (optional)">{({ id }) => <Textarea id={id} value={desc} onChange={(e) => setDesc(e.target.value)} rows={2} />}</Field>
        <fieldset>
          <legend className="hw-label">Gesprochen von</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {speakers.map((s) => (
              <Checkbox
                key={s.id}
                checked={ids.includes(s.id)}
                onCheckedChange={(v) => setIds((prev) => (v ? [...prev, s.id] : prev.filter((x) => x !== s.id)))}
                label={`${s.name} (${s.source_name})`}
              />
            ))}
          </div>
        </fieldset>
        {create.error ? <ErrorBox error={create.error} compact /> : null}
        <button type="submit" className="hidden" />
      </form>
    </Dialog>
  )
}

export function RolesSection({
  projectId,
  roles,
  speakers,
  suggestJob,
}: {
  projectId: string
  roles: Role[]
  speakers: Speaker[]
  suggestJob: Job | null
}) {
  const qc = useQueryClient()
  const [newOpen, setNewOpen] = useState(false)
  const [suggestError, setSuggestError] = useState<unknown>(null)
  const ai = useAiStart()
  const startSuggest = () => {
    setSuggestError(null)
    void ai.start({
      projectId,
      kind: 'suggest_roles',
      params: {},
      start: (planId) => speakerApi.suggestRoles(projectId, planId),
      onError: setSuggestError,
    })
  }
  const running = isActive(suggestJob)
  const pending = roles.filter((r) => !r.confirmed)
  const confirmed = roles.filter((r) => r.confirmed)
  const confirmAll = useMutation({
    mutationFn: async () => {
      for (const r of pending) await speakerApi.patchRole(r.id, { confirmed: true })
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: ['p', projectId] }),
  })
  return (
    <section aria-labelledby="roles-title" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="roles-title" className="flex-1 font-display text-xl font-semibold">
          Rollen & Figuren {roles.length ? <span className="text-base text-muted">({roles.length})</span> : null}
        </h2>
        <Button
          size="sm"
          icon={<Sparkles className="size-3.5" aria-hidden />}
          loading={ai.isPending || running}
          disabled={!speakers.length}
          onClick={startSuggest}
          data-testid="suggest-roles"
        >
          Rollennamen vorschlagen
        </Button>
        <Button size="sm" icon={<Plus className="size-3.5" aria-hidden />} onClick={() => setNewOpen(true)}>
          Rolle anlegen
        </Button>
      </div>
      <p className="text-sm text-muted">
        Die Text-KI schlägt anhand kurzer Transkriptproben Figurennamen vor – mit geprüften Belegstellen. Ohne Hinweis im Text bleibt ein
        Sprecher ohne Namen. Nichts wird ohne deine Bestätigung übernommen. Externe Ziele erhalten Daten erst nach Vorschau und Freigabe.
      </p>
      <AiTargetLine projectId={projectId} kind="suggest_roles" />
      {suggestJob && (running || suggestJob.status === 'failed') ? <InlineJob job={suggestJob} /> : null}
      {suggestError ? <ErrorBox error={suggestError} onRetry={startSuggest} /> : null}
      {ai.dialog}
      {pending.length ? (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-accent/40 bg-accent-soft px-4 py-3 text-sm">
          <Sparkles className="size-4 text-accent-text" aria-hidden />
          <p className="flex-1">
            {pending.length} {pending.length === 1 ? 'Vorschlag wartet' : 'Vorschläge warten'} auf deine Bestätigung.
          </p>
          <Button size="sm" variant="secondary" loading={confirmAll.isPending} onClick={() => confirmAll.mutate()}>
            Alle Vorschläge übernehmen
          </Button>
        </div>
      ) : null}
      {confirmAll.error ? <ErrorBox error={confirmAll.error} compact /> : null}
      {roles.length ? (
        <ul className="grid gap-3 xl:grid-cols-2">
          {[...pending, ...confirmed].map((r) => (
            <RoleCard key={r.id} projectId={projectId} role={r} speakers={speakers} />
          ))}
        </ul>
      ) : (
        <div className="flex items-center gap-3 rounded-xl border border-dashed border-line-strong px-4 py-6 text-sm text-muted">
          <UserRound className="size-5" aria-hidden />
          Noch keine Rollen. Lass Namen vorschlagen oder lege mindestens den „Erzähler“ an.
        </div>
      )}
      <NewRoleDialog projectId={projectId} speakers={speakers} open={newOpen} onOpenChange={setNewOpen} />
    </section>
  )
}
