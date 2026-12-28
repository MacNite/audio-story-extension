import { useEffect, useRef, useState } from 'react'
import type { AssignPart, TimelineSegment } from '../../../../api/types'
import { Button } from '../../../../components/ui/Button'
import { Notice } from '../../../../components/ui/ErrorBox'
import { Field, Input, Textarea } from '../../../../components/ui/Field'
import { parseClock } from '../../../../lib/format'
import { codePoints, formatTimecode, snapText } from './editorLogic'

/**
 * Nur einen Teil eines Abschnitts auswählen: Text markieren und – ohne zuverlässige Wortzeiten – die
 * Schnittzeiten bestätigen. Zeiten werden nie erfunden; vorgeschlagen wird nur, was der Nutzer markiert hat.
 */
export function PartPicker({
  segment,
  from,
  to,
  position,
  onDone,
  onCancel,
}: {
  segment: TimelineSegment
  /** Markierte Zeitgrenzen als Vorschlag */
  from?: number
  to?: number
  /** Aktuelle Abspielposition (zum Übernehmen) */
  position: () => number | null
  onDone: (p: AssignPart) => void
  onCancel: () => void
}) {
  const [sel, setSel] = useState<[number, number] | null>(null)
  const [a, setA] = useState(from != null ? formatTimecode(from) : '')
  const [b, setB] = useState(to != null ? formatTimecode(to) : '')
  const text = segment.text
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    // Reacts onSelect meldet Markierungen mit den Finger-Griffen nicht zuverlässig, die Browserereignisse schon
    const read = () => {
      const el = box.current
      if (el && document.activeElement === el) setSel(snapText(text, el.selectionStart, el.selectionEnd))
    }
    const el = box.current
    document.addEventListener('selectionchange', read)
    el?.addEventListener('select', read)
    return () => {
      document.removeEventListener('selectionchange', read)
      el?.removeEventListener('select', read)
    }
  }, [text])
  const needsTime = !segment.word_times
  const left = !!sel && !!text.slice(0, sel[0]).trim()
  const right = !!sel && !!text.slice(sel[1]).trim()
  const inside = (raw: string) => {
    const t = parseClock(raw)
    return t != null && t > segment.start && t < segment.end ? t : null
  }
  const ta = inside(a)
  const tb = inside(b)
  const order = !(left && right) || (ta != null && tb != null && ta < tb)
  const timesOk = !needsTime || ((!left || ta != null) && (!right || tb != null) && order)
  const span = `${formatTimecode(segment.start)} und ${formatTimecode(segment.end)}`
  const done = () => {
    if (!sel) return
    onDone({
      segment_id: segment.id,
      ...(left ? { from_char: codePoints(text.slice(0, sel[0])) } : {}),
      ...(right ? { to_char: codePoints(text.slice(0, sel[1])) } : {}),
      ...(needsTime && left && ta != null ? { from_time: ta } : {}),
      ...(needsTime && right && tb != null ? { to_time: tb } : {}),
    })
  }
  const time = (label: string, value: string, set: (v: string) => void, bad: boolean) => (
    <Field label={label} error={value && bad ? `Zeit zwischen ${span} eingeben.` : null}>
      {({ id, describedBy }) => (
        <span className="flex gap-2">
          <Input id={id} aria-describedby={describedBy} value={value} onChange={(e) => set(e.target.value)} placeholder="00:00:00.000" className="w-36 tabular-nums" />
          <Button
            onClick={() => {
              const t = position()
              if (t != null) set(formatTimecode(t))
            }}
            title="Aktuelle Abspielposition übernehmen"
          >
            Position
          </Button>
        </span>
      )}
    </Field>
  )
  return (
    <div className="space-y-3 rounded-xl border border-accent/40 bg-surface-2 p-3" data-testid="part-picker">
      <p className="text-sm font-semibold">Nur einen Teil zuordnen</p>
      {needsTime ? (
        <Notice tone="warning">
          {segment.edited ? 'Der Text wurde bearbeitet' : 'Für diesen Abschnitt gibt es keine Wortzeiten'} – markiere den gewünschten Text und
          bestätige die Zeit des Schnitts.
        </Notice>
      ) : null}
      <Field label="Text markieren (mit Maus, Finger oder Umschalt+Pfeil)">
        {({ id }) => (
          <Textarea
            ref={box}
            id={id}
            readOnly
            value={text}
            rows={3}
            data-testid="part-text"
          />
        )}
      </Field>
      <p className="text-sm" aria-live="polite">
        {sel ? (
          <>
            Zugeordnet wird: <strong>„{text.slice(sel[0], sel[1])}“</strong>
          </>
        ) : (
          <span className="text-muted">Noch kein Text markiert.</span>
        )}
      </p>
      {needsTime && (left || right) ? (
        <div className="flex flex-wrap gap-4">
          {left ? time('Schnitt am Anfang', a, setA, ta == null) : null}
          {right ? time('Schnitt am Ende', b, setB, tb == null) : null}
        </div>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" size="sm" disabled={!sel || !timesOk} onClick={done}>
          {left || right ? 'Teil auswählen' : 'Ganzen Abschnitt auswählen'}
        </Button>
        <Button variant="ghost" size="sm" onClick={onCancel}>
          Abbrechen
        </Button>
      </div>
    </div>
  )
}
