import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { resourceApi, resourceKeys, type CueLayer, type CueOverview, type LayerState } from '../../../api/resources'
import { useSaveActions, useSaveErrorWhere } from '../../../hooks/useSave'
import { RequestSequencer } from '../../../lib/saveCoordinator'
import { cueSaveKey } from './cueSaves'

export function useCueOverview(projectId: string, versionId: string | null | undefined) {
  return useQuery({
    queryKey: resourceKeys.cues(projectId, versionId ?? '-'),
    queryFn: () => resourceApi.cues(versionId as string),
    enabled: !!versionId,
  })
}

// Gemeinsam für alle Ansichten derselben Ebene (Bereich im Skript, Menü am Block)
const queue = new RequestSequencer()
let operations = 0

/**
 * Änderungen an einer Ebene speichern: streng nacheinander und jeweils auf dem zuletzt gespeicherten Stand,
 * damit schnelle Klicks sich nicht gegenseitig überschreiben. Wurde anderswo geändert, wird neu geladen.
 *
 * Jede Änderung hat einen eigenen Speicherschlüssel: Scheitert eine, bleibt ihr Fehler sichtbar, auch wenn
 * spätere Änderungen gelingen – bis sie wiederholt (auf dem dann aktuellen Stand) oder verworfen wird.
 */
export function useCueLayer(projectId: string, versionId: string, layer: CueLayer) {
  const qc = useQueryClient()
  const save = useSaveActions()
  const prefix = cueSaveKey(layer, versionId)
  const mine = useCallback((key: string) => key.startsWith(prefix), [prefix])
  const error = useSaveErrorWhere(mine)

  const change = useCallback(
    (fn: (current: LayerState, data: CueOverview) => LayerState): Promise<unknown> => {
      const key = resourceKeys.cues(projectId, versionId)
      const store = async () => {
        // Lädt nur nach, wenn der Stand fehlt oder als überholt markiert ist (z. B. nach einem Konflikt)
        const data = await qc.fetchQuery<CueOverview>({ queryKey: key, queryFn: () => resourceApi.cues(versionId), staleTime: Infinity })
        try {
          const saved = await resourceApi.saveCues(versionId, layer, fn(data.layers[layer], data))
          await qc.cancelQueries({ queryKey: key })
          qc.setQueryData(key, saved)
        } catch (err) {
          await qc.invalidateQueries({ queryKey: key })
          throw err
        }
        for (const name of ['plan', 'productions', 'resources', 'steps']) void qc.invalidateQueries({ queryKey: ['p', projectId, name] })
      }
      return save.run(`${prefix}${++operations}`, () => queue.run(prefix, store))
    },
    [qc, save, prefix, projectId, versionId, layer],
  )
  return useMemo(
    () => ({ change, error, retry: () => save.retryWhere(mine), discard: () => save.dismissWhere(mine) }),
    [change, error, save, mine],
  )
}
