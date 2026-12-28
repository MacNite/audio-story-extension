import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { errorCode } from '../../../../api/client'
import { speakerApi } from '../../../../api/endpoints'
import type { EditorOverview, ModeConflict, SpeakerMode } from '../../../../api/types'
import { Button } from '../../../../components/ui/Button'
import { Dialog } from '../../../../components/ui/Dialog'
import { ErrorBox } from '../../../../components/ui/ErrorBox'
import { Select } from '../../../../components/ui/Field'
import { formatClock, plural } from '../../../../lib/format'
import { useSpeakerActions } from '../useSpeakerActions'

const MODES: { value: SpeakerMode; label: string; help: string }[] = [
  {
    value: 'one_to_one',
    label: 'Sprecher = Rollen (1:1)',
    help: 'Jede Person spricht genau eine Figur. Du vergibst nur einen Namen – am einfachsten für Hörspiele und einfache Lesungen.',
  },
  {
    value: 'separate',
    label: 'Sprecher und Rollen getrennt',
    help: 'Eine Person kann mehrere Figuren oder den Erzähler sprechen. Sprecher und Rolle wählst du je Passage einzeln.',
  },
]

function Conflicts({ items, onJump }: { items: ModeConflict[]; onJump: (source: string, at: number) => void }) {
  return (
    <ul className="space-y-3" data-testid="mode-conflicts">
      {items.map((c) => (
        <li key={`${c.kind}${c.id}`} className="rounded-lg border border-line p-3 text-sm">
          <p className="font-semibold">
            {c.kind === 'speaker' ? 'Sprecher' : 'Rolle'} „{c.name}“ hat mehrere {c.kind === 'speaker' ? 'Rollen' : 'Sprecher'}:
          </p>
          <ul className="mt-1 space-y-1">
            {c.partners.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center gap-2">
                <span>
                  {p.name} –{' '}
                  <span className="text-muted">
                    {[p.linked && 'verknüpft', p.segments ? plural(p.segments, 'Passage', 'Passagen') : 'keine Passage'].filter(Boolean).join(', ')}
                  </span>
                </span>
                {p.example ? (
                  <Button size="sm" variant="ghost" onClick={() => p.example && onJump(p.example.source_id, p.example.start)}>
                    Zur Stelle {formatClock(p.example.start)}
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  )
}

/** Projektweiter Modus. Der Server prüft den Wechsel; bei Widersprüchen erscheint die Liste statt einer Änderung. */
export function ModeControls({ projectId, info, fresh, onJump }: { projectId: string; info: EditorOverview; fresh: boolean; onJump: (source: string, at: number) => void }) {
  const [open, setOpen] = useState(false)
  const { refreshAll } = useSpeakerActions(projectId)
  const change = useMutation({
    mutationFn: (mode: SpeakerMode) => speakerApi.setMode(projectId, mode),
    onSuccess: () => void refreshAll(),
    onError: (e) => {
      if (errorCode(e) !== 'speaker_mode_conflict') return
      void refreshAll()
      setOpen(true)
    },
  })
  const conflict = errorCode(change.error) === 'speaker_mode_conflict'
  if (!info.mode_chosen && fresh)
    return (
      <section aria-labelledby="mode-title" className="hw-card space-y-3 p-4" data-testid="mode-start">
        <h3 id="mode-title" className="font-semibold">
          Wie möchtest du zuordnen?
        </h3>
        <div className="grid gap-3 md:grid-cols-2">
          {MODES.map((m) => (
            <button
              key={m.value}
              type="button"
              disabled={change.isPending}
              onClick={() => change.mutate(m.value)}
              data-testid={`mode-${m.value}`}
              className="rounded-xl border border-line-strong bg-surface-2 p-4 text-left hover:border-accent hover:bg-surface-3"
            >
              <span className="block font-semibold">{m.label}</span>
              <span className="mt-1 block text-sm text-muted">{m.help}</span>
            </button>
          ))}
        </div>
        <p className="text-xs text-muted">Du kannst später jederzeit wechseln.</p>
        {change.error ? <ErrorBox error={change.error} compact /> : null}
      </section>
    )
  return (
    <>
      <label className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted">Modus</span>
        <Select
          className="w-auto max-w-full py-1.5"
          value={info.mode}
          disabled={change.isPending}
          onChange={(e) => change.mutate(e.target.value as SpeakerMode)}
          data-testid="mode-select"
        >
          {MODES.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </Select>
      </label>
      {change.error && !conflict ? <ErrorBox error={change.error} compact /> : null}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="1:1 passt noch nicht"
        description="Es wurde nichts geändert. Löse zuerst diese Mehrfachbeziehungen auf – im Editor oder unter „Sprecher & Rollen“."
        testId="mode-conflict-dialog"
      >
        <Conflicts
          items={info.conflicts}
          onJump={(s, at) => {
            setOpen(false)
            onJump(s, at)
          }}
        />
      </Dialog>
    </>
  )
}
