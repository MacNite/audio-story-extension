import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import { resourceApi, resourceKeys, type CueLayer, type CueOverview, type LayerState } from '../../../api/resources'
import { useSaveActions, useSaveError } from '../../../hooks/useSave'

export function useCueOverview(projectId: string, versionId: string | null | undefined) {
  return useQuery({
    queryKey: resourceKeys.cues(projectId, versionId ?? '-'),
    queryFn: () => resourceApi.cues(versionId as string),
    enabled: !!versionId,
  })
}

// Gemeinsam für alle Ansichten derselben Ebene (Bereich im Skript, Menü am Block)
const chains = new Map<string, Promise<unknown>>()

/**
 * Änderungen an einer Ebene speichern: streng nacheinander und jeweils auf dem zuletzt gespeicherten Stand,
 * damit schnelle Klicks sich nicht gegenseitig überschreiben. Wurde anderswo geändert, wird neu geladen.
 */
export function useCueLayer(projectId: string, versionId: string, layer: CueLayer) {
  const qc = useQueryClient()
  const save = useSaveActions()
  const saveKey = `cues:${layer}:${versionId}`
  const error = useSaveError(saveKey)
  useEffect(() => save.register(saveKey, () => chains.get(saveKey)), [save, saveKey])

  const change = useCallback(
    (fn: (current: LayerState, data: CueOverview) => LayerState): Promise<unknown> => {
      const key = resourceKeys.cues(projectId, versionId)
      const next = (chains.get(saveKey) ?? Promise.resolve()).then(() =>
        save.run(saveKey, async () => {
          const data = qc.getQueryData<CueOverview>(key) ?? (await qc.fetchQuery<CueOverview>({ queryKey: key, queryFn: () => resourceApi.cues(versionId) }))
          try {
            const saved = await resourceApi.saveCues(versionId, layer, fn(data.layers[layer], data))
            await qc.cancelQueries({ queryKey: key })
            qc.setQueryData(key, saved)
          } catch (err) {
            await qc.invalidateQueries({ queryKey: key })
            throw err
          }
          for (const name of ['plan', 'productions', 'resources']) void qc.invalidateQueries({ queryKey: ['p', projectId, name] })
        }),
      )
      chains.set(saveKey, next)
      return next
    },
    [qc, save, saveKey, projectId, versionId, layer],
  )
  return { change, error }
}
