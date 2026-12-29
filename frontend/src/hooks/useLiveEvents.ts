import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { CLIENT_ID } from '../api/client'
import { jobApi } from '../api/endpoints'
import { qk } from '../api/keys'
import type { Job, LiveEvent } from '../api/types'
import { LiveConnection, type LiveMode } from '../lib/live'
import { isActive, isTerminal, upsertJob } from './useJobs'

const GLOBAL_KINDS = new Set(['model_download_asr', 'model_download_tts', 'ollama_pull'])

/**
 * Live-Ereignisse (SSE) für ein Projekt oder global. Bei wiederholten Fehlern Rückfall auf
 * Abfragen alle 3 s. Abgeschlossene Aufträge und Projektänderungen laden die betroffenen
 * Daten neu (alle Abfragen mit Präfix ['p', projectId]). Eigene Änderungen dieses Tabs sind schon bekannt.
 */
export function useLiveEvents(projectId: string | null): LiveMode {
  const qc = useQueryClient()
  const [mode, setMode] = useState<LiveMode>(() => (typeof EventSource === 'undefined' ? 'polling' : 'connecting'))
  const lastStatus = useRef(new Map<string, string>())
  const prevActive = useRef<Set<string> | null>(null)
  const lastChange = useRef<string | null>(null)

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null
    const pending = new Set<string>()
    const invalidate = (pid: string | null) => {
      pending.add(pid ?? '*')
      if (timer) return
      timer = setTimeout(() => {
        timer = null
        for (const p of pending) {
          if (p === '*') {
            void qc.invalidateQueries({ queryKey: qk.setup })
            void qc.invalidateQueries({ queryKey: qk.globalJobs })
          } else {
            void qc.invalidateQueries({ queryKey: ['p', p] })
          }
        }
        pending.clear()
        void qc.invalidateQueries({ queryKey: qk.projects })
      }, 250)
    }

    const onEvent = (ev: LiveEvent) => {
      if (ev.type === 'job') {
        const job = ev.data as Job
        if (!job || typeof job !== 'object' || !job.id) return
        upsertJob(qc, job)
        const before = lastStatus.current.get(job.id)
        lastStatus.current.set(job.id, job.status)
        if (before !== job.status && (isTerminal(job) || before === undefined)) {
          invalidate(job.project_id)
          if (GLOBAL_KINDS.has(job.kind)) invalidate(null)
        }
      } else if (ev.type === 'project') {
        if ((ev.data as { origin?: string } | null)?.origin === CLIENT_ID) return
        invalidate(ev.project_id ?? projectId)
      }
    }

    const onPoll = async () => {
      const [active, change] = await Promise.all([
        jobApi.list(projectId, { active: true, limit: 50 }),
        projectId ? jobApi.changes(projectId) : null,
      ])
      for (const j of active) upsertJob(qc, j)
      const ids = new Set(active.map((j) => j.id))
      const prev = prevActive.current
      const revision = change?.revision ?? ''
      const changed = !prev || prev.size !== ids.size || [...prev].some((id) => !ids.has(id)) || revision !== lastChange.current
      lastChange.current = revision
      prevActive.current = ids
      if (changed) {
        if (projectId) void qc.invalidateQueries({ queryKey: ['p', projectId] })
        else {
          void qc.invalidateQueries({ queryKey: qk.setup })
          void qc.invalidateQueries({ queryKey: qk.globalJobs })
          void qc.invalidateQueries({ queryKey: qk.projects })
        }
      } else if (projectId) {
        void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
        if (active.some(isActive)) void qc.invalidateQueries({ queryKey: qk.jobs(projectId) })
      }
    }

    const url = projectId ? `/api/events?project_id=${encodeURIComponent(projectId)}` : '/api/events'
    const conn = new LiveConnection({
      url,
      onEvent,
      onPoll,
      onResync: () => {
        if (projectId) void qc.invalidateQueries({ queryKey: ['p', projectId] })
        void qc.invalidateQueries({ queryKey: qk.projects })
      },
      onModeChange: setMode,
    })
    if (typeof EventSource === 'undefined') {
      const id = setInterval(
        () =>
          void onPoll().then(
            () => setMode('polling'),
            () => setMode('offline'),
          ),
        3000,
      )
      return () => clearInterval(id)
    }
    conn.start()
    return () => {
      conn.stop()
      if (timer) clearTimeout(timer)
    }
  }, [projectId, qc])

  return mode
}
