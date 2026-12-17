import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { ConfirmDialog } from './ConfirmDialog'

function Harness({ onConfirm }: { onConfirm: () => Promise<unknown> }) {
  const [open, setOpen] = useState(true)
  return (
    <>
      <p>{open ? 'offen' : 'geschlossen'}</p>
      <ConfirmDialog open={open} onOpenChange={setOpen} title="Projekt löschen?" confirmLabel="Endgültig löschen" onConfirm={onConfirm} danger>
        <p>Kann nicht rückgängig gemacht werden.</p>
      </ConfirmDialog>
    </>
  )
}

describe('ConfirmDialog', () => {
  it('zeigt Serverfehler mit Hinweis im Dialog und bleibt offen', async () => {
    const onConfirm = vi.fn().mockRejectedValue(new ApiError(409, 'Es läuft noch ein Auftrag.', 'Warte, bis er fertig ist.'))
    render(<Harness onConfirm={onConfirm} />)
    expect(screen.getByRole('alertdialog', { name: 'Projekt löschen?' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Endgültig löschen' }))
    expect(await screen.findByText('Es läuft noch ein Auftrag.')).toBeInTheDocument()
    expect(screen.getByText('Warte, bis er fertig ist.')).toBeInTheDocument()
    expect(screen.getByText('offen')).toBeInTheDocument()
  })

  it('schließt nach erfolgreicher Bestätigung', async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined)
    render(<Harness onConfirm={onConfirm} />)
    await userEvent.click(screen.getByRole('button', { name: 'Endgültig löschen' }))
    expect(await screen.findByText('geschlossen')).toBeInTheDocument()
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('lässt sich per Tastatur abbrechen', async () => {
    const onConfirm = vi.fn()
    render(<Harness onConfirm={onConfirm} />)
    await userEvent.keyboard('{Escape}')
    expect(await screen.findByText('geschlossen')).toBeInTheDocument()
    expect(onConfirm).not.toHaveBeenCalled()
  })
})
