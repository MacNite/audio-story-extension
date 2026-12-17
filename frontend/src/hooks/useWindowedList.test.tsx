import { render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, it } from 'vitest'
import { useWindowedList } from './useWindowedList'

const KEYS = Array.from({ length: 2000 }, (_, i) => `z${i}`)
const estimate = () => 50

function List({ enabled, pinned }: { enabled: boolean; pinned: (string | null)[] }) {
  const listRef = useRef<HTMLOListElement>(null)
  const { items } = useWindowedList({ listRef, keys: KEYS, enabled, estimate, pinned, rowKeyAttribute: 'data-key' })
  return (
    <ol ref={listRef} aria-label="Zeilen">
      {items.map((it) =>
        it.kind === 'spacer' ? (
          <li key={it.key} aria-hidden="true" data-testid="platz" style={{ height: it.height }} />
        ) : (
          <li key={KEYS[it.index]} data-key={KEYS[it.index]}>
            Zeile {it.index}
          </li>
        ),
      )}
    </ol>
  )
}

describe('useWindowedList', () => {
  it('rendert nur das Fenster und hält angeheftete Zeilen (Fokus, Bearbeitung) eingehängt', () => {
    render(<List enabled pinned={['z1500', null]} />)
    const rows = screen.getAllByRole('listitem')
    expect(rows.length).toBeLessThan(60)
    expect(screen.getByText('Zeile 0')).toBeInTheDocument()
    expect(screen.getByText('Zeile 1500')).toBeInTheDocument()
    expect(screen.queryByText('Zeile 1000')).toBeNull()
    // Platzhalter ersetzen die ausgelassenen Zeilen: 1500 - Fenster … und alles nach Zeile 1500
    const spacers = screen.getAllByTestId('platz', { exact: false })
    expect(spacers).toHaveLength(2)
    expect(spacers[1].style.height).toBe(`${(2000 - 1501) * 54 - 4}px`)
  })

  it('rendert kleine Listen vollständig', () => {
    render(<List enabled={false} pinned={[]} />)
    expect(screen.getAllByRole('listitem')).toHaveLength(2000)
    expect(screen.queryByTestId('platz')).toBeNull()
  })
})
