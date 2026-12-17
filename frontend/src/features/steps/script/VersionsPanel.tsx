import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Eye, GitCompare, History } from 'lucide-react'
import { useState } from 'react'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { DiffEntry, Role, ScriptList, ScriptVersionDetail, ScriptVersionSummary } from '../../../api/types'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Select } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { cn } from '../../../lib/cn'
import { formatDateTime } from '../../../lib/format'
import { SCRIPT_STATUS_LABEL } from './scriptLogic'

const MODE_LABEL = { template: 'Vorlage', import: 'Import', transcript: 'Transkripte' } as const
const FIELD_LABEL: Record<string, string> = {
  text: 'Text',
  direction: 'Regie',
  role_id: 'Rolle',
  voice_id: 'Stimme',
  pause_ms: 'Pause',
  sfx: 'Geräusche',
  music: 'Musik',
  chapter: 'Kapitel',
  order: 'Reihenfolge',
  title: 'Titel',
}

function DiffDialog({
  projectId,
  a,
  b,
  roles,
  onClose,
}: {
  projectId: string
  a: ScriptVersionSummary
  b: ScriptVersionSummary
  roles: Role[]
  onClose: () => void
}) {
  const q = useQuery({ queryKey: qk.diff(projectId, a.id, b.id), queryFn: () => scriptApi.diff(a.id, b.id) })
  const roleName = (id: string | null | undefined) => roles.find((r) => r.id === id)?.name ?? '–'
  const counts = (q.data ?? []).reduce<Record<string, number>>((acc, d) => ({ ...acc, [d.change]: (acc[d.change] ?? 0) + 1 }), {})
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`Version ${a.number} → Version ${b.number}`} size="xl" testId="diff-dialog"
      description={`${counts.added ?? 0} hinzugefügt · ${counts.changed ?? 0} geändert · ${counts.removed ?? 0} entfernt`}>
      {q.isPending ? <Spinner label="Vergleiche …" /> : null}
      {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
      {q.data && !q.data.length ? <p className="text-sm text-muted">Keine Unterschiede.</p> : null}
      <ul className="space-y-3">
        {(q.data ?? []).map((d: DiffEntry) => (
          <li
            key={`${d.kind ?? 'block'}-${d.stable_id}-${d.change}`}
            className={cn(
              'rounded-xl border p-3 text-sm',
              d.change === 'added' ? 'border-success/40 bg-success-soft' : d.change === 'removed' ? 'border-danger/40 bg-danger-soft' : 'border-line bg-surface-1',
            )}
          >
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <Badge tone={d.change === 'added' ? 'success' : d.change === 'removed' ? 'danger' : 'info'}>
                {d.change === 'added' ? 'Hinzugefügt' : d.change === 'removed' ? 'Entfernt' : 'Geändert'}
              </Badge>
              {d.kind === 'chapter' ? (
                <span className="text-xs font-medium text-muted">Kapitel</span>
              ) : (
                <span className="text-xs text-muted">{roleName((d.new ?? d.old)?.role_id)}</span>
              )}
              {d.fields?.length ? <span className="text-xs text-subtle">Felder: {d.fields.map((f) => FIELD_LABEL[f] ?? f).join(', ')}</span> : null}
            </div>
            {d.kind === 'chapter' ? (
              <p>
                {d.change === 'changed' && d.fields?.includes('title') ? (
                  <>
                    <span className="line-through decoration-danger/50">{d.old_title}</span> → {d.new_title}
                  </>
                ) : (
                  (d.new_title ?? d.old_title)
                )}
                {d.fields?.includes('order') ? <span className="text-xs text-muted"> – an andere Stelle verschoben</span> : null}
              </p>
            ) : d.change === 'changed' && d.old && d.new && !d.fields?.some((f) => f !== 'chapter' && f !== 'order') ? (
              <div>
                <p>{d.new.text}</p>
                <p className="text-xs text-muted">
                  {d.fields?.includes('chapter')
                    ? `Verschoben: ${d.old_chapter || '–'} → ${d.new_chapter || '–'}`
                    : 'Innerhalb des Kapitels verschoben'}
                </p>
              </div>
            ) : d.change === 'changed' && d.old && d.new ? (
              <div className="grid gap-2 md:grid-cols-2">
                <div>
                  <p className="hw-eyebrow">Vorher</p>
                  <p className="line-through decoration-danger/50">{d.old.text}</p>
                  {d.old.direction ? <p className="text-xs text-muted italic">Regie: {d.old.direction}</p> : null}
                </div>
                <div>
                  <p className="hw-eyebrow">Nachher</p>
                  <p>{d.new.text}</p>
                  {d.new.direction ? <p className="text-xs text-muted italic">Regie: {d.new.direction}</p> : null}
                </div>
                {d.fields?.includes('chapter') ? (
                  <p className="text-xs text-muted md:col-span-2">
                    Kapitel: {d.old_chapter || '–'} → {d.new_chapter || '–'}
                  </p>
                ) : null}
              </div>
            ) : (
              <p>{(d.new ?? d.old)?.text}</p>
            )}
          </li>
        ))}
      </ul>
    </Dialog>
  )
}

export function VersionsPanel({
  projectId,
  list,
  currentId,
  roles,
  onOpen,
}: {
  projectId: string
  list: ScriptList
  currentId: string | null
  roles: Role[]
  onOpen: (v: ScriptVersionDetail | ScriptVersionSummary) => void
}) {
  const qc = useQueryClient()
  const [compareA, setCompareA] = useState<string>('')
  const [diff, setDiff] = useState<{ a: ScriptVersionSummary; b: ScriptVersionSummary } | null>(null)
  const [restore, setRestore] = useState<ScriptVersionSummary | null>(null)
  const fork = useMutation({
    mutationFn: (id: string) => scriptApi.fork(id),
    onSuccess: (v) => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      onOpen(v)
    },
  })
  const current = list.versions.find((v) => v.id === currentId)
  return (
    <section className="space-y-4" aria-labelledby="versions-title" data-testid="versions-panel">
      <h2 id="versions-title" className="flex items-center gap-2 font-display text-xl font-semibold">
        <History className="size-5 text-accent-text" aria-hidden /> Versionen
      </h2>
      <p className="text-sm text-muted">
        Freigegebene Versionen sind schreibgeschützt und bleiben erhalten. Es gibt höchstens einen Entwurf; „Wiederherstellen“ legt aus einer
        älteren Version einen neuen Entwurf an.
      </p>
      {current && list.versions.length > 1 ? (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-surface-1 px-3 py-2 text-sm">
          <GitCompare className="size-4 text-muted" aria-hidden />
          <span>Version {current.number} vergleichen mit</span>
          <Select value={compareA} onChange={(e) => setCompareA(e.target.value)} className="w-auto py-1" aria-label="Vergleichsversion">
            <option value="">Version wählen …</option>
            {list.versions
              .filter((v) => v.id !== current.id)
              .map((v) => (
                <option key={v.id} value={v.id}>
                  Version {v.number} – {v.title}
                </option>
              ))}
          </Select>
          <Button
            size="sm"
            disabled={!compareA}
            onClick={() => {
              const a = list.versions.find((v) => v.id === compareA)
              if (a) setDiff(a.number < current.number ? { a, b: current } : { a: current, b: a })
            }}
          >
            Unterschiede anzeigen
          </Button>
        </div>
      ) : null}
      {fork.error ? <ErrorBox error={fork.error} compact /> : null}
      <ul className="space-y-2">
        {list.versions.map((v) => (
          <li
            key={v.id}
            className={cn('flex flex-wrap items-center gap-3 rounded-xl border px-4 py-3', v.id === currentId ? 'border-accent bg-accent-soft/40' : 'border-line bg-surface-1')}
            data-testid="script-version-row"
          >
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">Version {v.number}</span>
                <span className="truncate">{v.title}</span>
                <Badge tone={v.status === 'approved' ? 'success' : v.status === 'draft' ? 'warning' : 'neutral'}>{SCRIPT_STATUS_LABEL[v.status]}</Badge>
                <Badge>{MODE_LABEL[v.mode]}</Badge>
              </p>
              <p className="text-xs text-muted">
                Erstellt {formatDateTime(v.created_at)}
                {v.approved_at ? ` · freigegeben ${formatDateTime(v.approved_at)}` : ''}
                {v.note ? ` · ${v.note}` : ''}
              </p>
            </div>
            <Button size="sm" variant="ghost" icon={<Eye className="size-3.5" aria-hidden />} onClick={() => onOpen(v)} disabled={v.id === currentId}>
              Öffnen
            </Button>
            {v.status !== 'draft' ? (
              <>
                <Button size="sm" variant="ghost" icon={<Copy className="size-3.5" aria-hidden />} loading={fork.isPending && fork.variables === v.id} disabled={!!list.draft_id} title={list.draft_id ? 'Es gibt bereits einen Entwurf' : undefined} onClick={() => fork.mutate(v.id)}>
                  Als Entwurf weiterbearbeiten
                </Button>
                <Button size="sm" variant="ghost" icon={<History className="size-3.5" aria-hidden />} onClick={() => setRestore(v)}>
                  Wiederherstellen
                </Button>
              </>
            ) : null}
          </li>
        ))}
      </ul>
      {diff ? <DiffDialog projectId={projectId} a={diff.a} b={diff.b} roles={roles} onClose={() => setDiff(null)} /> : null}
      <ConfirmDialog
        open={!!restore}
        onOpenChange={(o) => !o && setRestore(null)}
        title={`Version ${restore?.number ?? ''} wiederherstellen?`}
        confirmLabel="Wiederherstellen"
        onConfirm={async () => {
          if (!restore) return
          const v = await scriptApi.restore(restore.id)
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
          onOpen(v)
        }}
      >
        <p>
          Aus Version {restore?.number} entsteht ein neuer Entwurf.
          {list.draft_id ? ' Der bisherige Entwurf wird archiviert (nicht gelöscht).' : ''} Freigegebene Versionen bleiben unverändert.
        </p>
      </ConfirmDialog>
    </section>
  )
}
