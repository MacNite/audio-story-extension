import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, SpeakerOverview } from '../../../api/types'
import { useSave, useSaveError } from '../../../hooks/useSave'

/**
 * Sprecherauswahl einer Rolle. Der Server erhält immer die vollständige Liste; deshalb baut jede Änderung auf der
 * zuletzt gewünschten Auswahl auf (nicht auf dem evtl. älteren Serverstand) und Anfragen laufen nacheinander.
 * Schlägt das Speichern fehl, bleibt die Auswahl stehen und kann erneut gesendet oder verworfen werden.
 */
export function useRoleSpeakers(projectId: string, role: Pick<Role, 'id' | 'speaker_ids'>) {
  const qc = useQueryClient()
  const save = useSave()
  const key = `role:${role.id}:speakers`
  const error = useSaveError(key)
  const [local, setLocal] = useState<string[] | null>(null)
  const wanted = useRef<string[] | null>(null)
  const chain = useRef<Promise<void>>(Promise.resolve())

  const send = () => {
    const job = chain.current
      .catch(() => undefined)
      .then(async () => {
        const ids = wanted.current
        if (!ids) return // eine frühere Anfrage hat diesen Stand schon übertragen
        await speakerApi.patchRole(role.id, { speaker_ids: ids })
        qc.setQueryData<SpeakerOverview>(qk.speakers(projectId), (prev) =>
          prev ? { ...prev, roles: prev.roles.map((r) => (r.id === role.id ? { ...r, speaker_ids: ids } : r)) } : prev,
        )
        await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
        for (const k of [qk.steps(projectId), qk.voices(projectId), qk.casting(projectId)]) void qc.invalidateQueries({ queryKey: k })
        if (wanted.current === ids) {
          wanted.current = null
          setLocal(null)
        }
      })
    chain.current = job
    return job
  }

  const toggle = (speakerId: string, selected: boolean) => {
    const base = (wanted.current ?? role.speaker_ids).filter((x) => x !== speakerId)
    wanted.current = selected ? [...base, speakerId] : base
    setLocal(wanted.current)
    void save.run(key, send)
  }
  const retry = () => void save.run(key, send)
  const discard = () => {
    wanted.current = null
    setLocal(null)
    save.dismiss(key)
  }
  return { ids: local ?? role.speaker_ids, toggle, error, retry, discard }
}
