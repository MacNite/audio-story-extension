import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useEffect, useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SaveActions } from '../lib/saveCoordinator'
import { useAutosaveText } from './useAutosaveText'
import { SaveProvider, useSaveActions } from './useSave'

function deferred<T = void>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const KEY = 'block:b1:text'

/** Feld wie im Skript: Speichern über `run`, Serverwert kommt von außen (Cache). */
function Field({ server, request }: { server: string; request: (v: string) => Promise<void> }) {
  const actions = useSaveActions()
  const field = useAutosaveText({
    id: KEY,
    value: server,
    delay: 1000,
    save: async (v) => (await actions.run(KEY, async () => (await request(v), true))) === true,
  })
  return (
    <>
      <textarea aria-label="Gesprochener Text" value={field.text} onChange={(e) => field.onChange(e.target.value)} onBlur={field.onBlur} />
      {field.error ? <p role="alert">Nicht gespeichert: {field.error.message}</p> : null}
      <button type="button" onClick={() => void field.commit()}>
        Erneut speichern
      </button>
    </>
  )
}

let actionsRef: SaveActions | null = null
function Probe() {
  const actions = useSaveActions()
  useEffect(() => {
    actionsRef = actions
  }, [actions])
  return null
}

/** Simuliert den Query-Cache: der Serverwert lässt sich von außen setzen. */
let setServer: (v: string) => void = () => {}
function Harness({ request, initial = 'Hallo', show = true }: { request: (v: string) => Promise<void>; initial?: string; show?: boolean }) {
  const [server, set] = useState(initial)
  useEffect(() => {
    setServer = set
  }, [])
  return (
    <SaveProvider>
      <Probe />
      {show ? <Field server={server} request={request} /> : null}
    </SaveProvider>
  )
}

const area = () => screen.getByLabelText('Gesprochener Text') as HTMLTextAreaElement

afterEach(() => {
  vi.useRealTimers()
  actionsRef = null
})

describe('useAutosaveText', () => {
  it('speichert verzögert nach der Eingabe', () => {
    vi.useFakeTimers()
    const request = vi.fn().mockResolvedValue(undefined)
    render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Hallo Welt' } })
    expect(request).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1000))
    expect(request).toHaveBeenCalledWith('Hallo Welt')
  })

  it('speichert wartende Eingaben beim Aushängen (Kapitel- oder Fassungswechsel), statt sie zu verwerfen', () => {
    const request = vi.fn().mockResolvedValue(undefined)
    const { rerender } = render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Noch nicht gespeichert' } })
    rerender(<Harness request={request} show={false} />)
    expect(request).toHaveBeenCalledWith('Noch nicht gespeichert')
  })

  it('eine ältere Antwort überschreibt keine neuere lokale Eingabe', async () => {
    const first = deferred()
    const request = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValue(undefined)
    render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Hallo A' } })
    fireEvent.blur(area())
    expect(request).toHaveBeenCalledWith('Hallo A')
    // Weitertippen, während die erste Anfrage noch läuft
    fireEvent.change(area(), { target: { value: 'Hallo AB' } })
    await act(async () => {
      first.resolve()
      setServer('Hallo A') // langsame Antwort landet im Cache
    })
    expect(area().value).toBe('Hallo AB')
    // Die neuere Eingabe wird anschließend gespeichert
    fireEvent.blur(area())
    expect(request).toHaveBeenLastCalledWith('Hallo AB')
  })

  it('übernimmt neue Serverwerte, solange es keine lokale Änderung gibt', () => {
    const request = vi.fn().mockResolvedValue(undefined)
    render(<Harness request={request} />)
    act(() => setServer('Neu vom Server'))
    expect(area().value).toBe('Neu vom Server')
    expect(request).not.toHaveBeenCalled()
  })

  it('flushAll schickt wartende Eingaben sofort und wartet auf die Antwort', async () => {
    const pending = deferred()
    const request = vi.fn().mockReturnValue(pending.promise)
    render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Vor der Freigabe' } })
    let result: boolean | null = null
    let flushing!: Promise<boolean>
    act(() => {
      flushing = actionsRef!.flushAll().then((ok) => (result = ok))
    })
    expect(request).toHaveBeenCalledWith('Vor der Freigabe')
    await act(async () => {
      await Promise.resolve()
    })
    expect(result).toBeNull()
    await act(async () => {
      pending.resolve()
      await flushing
    })
    expect(result).toBe(true)
  })

  it('zeigt Speicherfehler, bis ein neuer Versuch gelingt', async () => {
    const request = vi.fn().mockRejectedValueOnce(new Error('Server nicht erreichbar.')).mockResolvedValue(undefined)
    render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Wichtig' } })
    fireEvent.blur(area())
    expect(await screen.findByRole('alert')).toHaveTextContent('Server nicht erreichbar.')
    // Eingabe bleibt erhalten, Freigabe wäre gesperrt
    expect(area().value).toBe('Wichtig')
    let ok: boolean | null = null
    await act(async () => {
      ok = await actionsRef!.flushAll()
    })
    expect(ok).toBe(false)
    expect(screen.getByRole('alert')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Erneut speichern' }))
    expect(request).toHaveBeenLastCalledWith('Wichtig')
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('verwirft einen alten Fehler, wenn die Eingabe auf den gespeicherten Stand zurückgesetzt wird', async () => {
    const request = vi.fn().mockRejectedValueOnce(new Error('kaputt'))
    render(<Harness request={request} />)
    fireEvent.change(area(), { target: { value: 'Hallo?' } })
    fireEvent.blur(area())
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    fireEvent.change(area(), { target: { value: 'Hallo' } })
    await act(async () => {
      fireEvent.blur(area())
    })
    expect(screen.queryByRole('alert')).toBeNull()
    expect(request).toHaveBeenCalledTimes(1)
  })
})
