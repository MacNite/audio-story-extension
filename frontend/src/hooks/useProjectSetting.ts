import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { projectApi } from '../api/endpoints'
import { qk } from '../api/keys'
import type { Project } from '../api/types'
import { useSave, useSaveError } from './useSave'

type Setting = 'source_mode' | 'existing_roles_only'

/**
 * Projekteinstellung mit sofortiger Anzeige: Bis der Server geantwortet hat, gilt der neue Wert; schlägt das
 * Speichern fehl, springt die Anzeige auf den gespeicherten Stand zurück und der Fehler bleibt sichtbar.
 */
export function useProjectSetting<K extends Setting>(projectId: string, key: K, saved: Project[K]) {
  const qc = useQueryClient()
  const save = useSave()
  const saveKey = `project:${key}`
  const error = useSaveError(saveKey)
  const [pending, setPending] = useState<{ value: Project[K] } | null>(null)
  const change = async (value: Project[K]) => {
    if (pending || value === saved) return
    setPending({ value })
    await save.run(saveKey, async () => {
      const p = await projectApi.patch(projectId, { [key]: value } as Partial<Pick<Project, Setting>>)
      qc.setQueryData<Project>(qk.project(projectId), (prev) => (prev ? { ...prev, [key]: p[key] } : prev))
      // Bibel, Fassungen, Pläne und Besetzung hängen davon ab
      await qc.invalidateQueries({ queryKey: ['p', projectId] })
    })
    setPending(null)
  }
  return { value: pending ? pending.value : saved, change, saving: !!pending, error }
}
