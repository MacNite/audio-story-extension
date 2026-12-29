import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { resourceApi, resourceKeys, type AudioResource, type ResourceList } from '../../../api/resources'
import { useSaveActions } from '../../../hooks/useSave'
import { RequestSequencer } from '../../../lib/saveCoordinator'

/**
 * Reihenfolge der Audioressourcen: sofort sichtbar, aber streng nacheinander gespeichert – die letzte Aktion
 * gewinnt. Jede Anfrage nennt den Stand, von dem sie ausgeht; hat jemand anders sortiert, lehnt der Server ab
 * und die aktuelle Reihenfolge erscheint.
 */
export function useResourceOrder(projectId: string, server: AudioResource[]) {
  const qc = useQueryClient()
  const save = useSaveActions()
  const [queue] = useState(() => new RequestSequencer())
  const [wanted, setWanted] = useState<string[] | null>(null)
  const open = useRef(false)
  const base = useRef<string[]>([])

  const reorder = (ids: string[]) => {
    if (!open.current) base.current = server.map((r) => r.id)
    open.current = true
    setWanted(ids)
    void save.run('resource-order', () =>
      queue.run('order', async (ticket) => {
        try {
          await resourceApi.order(projectId, ids, base.current)
          base.current = ids
        } finally {
          if (ticket.isLatest()) {
            await qc.invalidateQueries({ queryKey: ['p', projectId] })
            // Während des Nachladens kann schon wieder sortiert worden sein
            if (ticket.isLatest()) {
              const now = qc.getQueryData<ResourceList>(resourceKeys.list(projectId))
              if (now) base.current = now.resources.map((r) => r.id)
              open.current = false
              setWanted(null)
            }
          }
        }
      }),
    )
  }
  const place = (r: AudioResource) => {
    const i = wanted ? wanted.indexOf(r.id) : -1
    return i < 0 ? Infinity : i
  }
  // Gleichstand (Infinity − Infinity) vermeiden: neue Dateien bleiben in Serverreihenfolge am Ende
  const resources = wanted ? [...server].sort((a, b) => (place(a) === place(b) ? 0 : place(a) - place(b))) : server
  return { resources, reorder }
}
