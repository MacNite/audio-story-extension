import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, ClipboardCopy, Download, FileCheck2 } from 'lucide-react'
import { useId, useState } from 'react'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Me, ExternalExportBody, ExternalImportBody, ExternalImportResult, ExternalPackage, ExternalTask, ScriptVersionDetail } from '../../../api/types'
import { Button } from '../../../components/ui/Button'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Select, Textarea } from '../../../components/ui/Field'
import { useToast } from '../../../components/ui/Toast'
import { RoleLimitNote } from './RoleLimit'
import { copyText, downloadText, EXTERNAL_TASK_LABEL, importSummary, missingScenes } from './externalChatLogic'

type Failed = Extract<ExternalImportResult, { ok: false }>

/**
 * Externer Chat ohne API-Zugang: Hörwerk erstellt ein Auftragspaket (Markdown) für einen beliebigen Chat und
 * übernimmt die JSON-Antwort nach denselben Prüfungen wie bei der eingebauten Text-KI. Die App sendet nichts.
 * Wird nur bei geöffnetem Dialog eingebunden – jeder Aufruf beginnt mit frischem Zustand.
 */
export function ExternalChatDialog({
  open,
  onOpenChange,
  projectId,
  version,
  initialTask,
  initialChapter = 0,
  sceneId,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  projectId: string
  /** Fehlt bei der Serienbibel */
  version?: ScriptVersionDetail
  initialTask: ExternalTask
  initialChapter?: number
  sceneId?: string
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const uid = useId()
  const [task, setTask] = useState<ExternalTask>(initialTask)
  const [chapter, setChapter] = useState(initialChapter)
  const [instruction, setInstruction] = useState('')
  const [allScenes, setAllScenes] = useState(false)
  const [ack, setAck] = useState(false)
  const [pkg, setPkg] = useState<ExternalPackage | null>(null)
  const [reply, setReply] = useState('')
  const [replace, setReplace] = useState(false)
  const [failed, setFailed] = useState<Failed | null>(null)
  const [copied, setCopied] = useState<'paket' | 'korrektur' | null>(null)

  // Konten ohne Berechtigung „Externe Text-KI“ dürfen kein Paket erstellen (der Server lehnt es ebenfalls ab)
  const me = qc.getQueryData<Me>(qk.me)
  const mayExport = !me || me.allow_external_ai
  const tasksQ = useQuery({ queryKey: ['external-chat-tasks'], queryFn: scriptApi.externalTasks, staleTime: Infinity, enabled: open })
  const categories = tasksQ.data?.tasks.find((t) => t.id === task)?.categories ?? []
  const chapters = version?.outline.chapters ?? []
  const isBible = task === 'bible'
  const openScenes = task === 'chapter' && version ? missingScenes(version, chapter) : []

  const target = (): Pick<ExternalExportBody, 'task' | 'chapter_index' | 'scene_id'> => ({
    task,
    chapter_index: task === 'chapter' ? chapter : null,
    scene_id: task === 'scene' ? (sceneId ?? null) : null,
  })

  const exportM = useMutation({
    mutationFn: () => {
      const body: ExternalExportBody = { ...target(), instruction, only_missing: !allScenes, ack }
      return isBible ? scriptApi.bibleExternalExport(projectId, body) : scriptApi.externalExport(version!.id, body)
    },
    onSuccess: (p) => {
      setPkg(p)
      setFailed(null)
    },
  })

  const importM = useMutation({
    mutationFn: () => {
      const body: ExternalImportBody = { ...target(), text: reply, replace_existing: replace }
      return isBible ? scriptApi.bibleExternalImport(projectId, body) : scriptApi.externalImport(version!.id, body)
    },
    onSuccess: async (res) => {
      if (!res.ok) {
        setFailed(res)
        return
      }
      setFailed(null)
      toast.success('Antwort übernommen', importSummary(res))
      await qc.invalidateQueries({ queryKey: isBible ? qk.bible(projectId) : ['p', projectId] })
      onOpenChange(false)
    },
  })

  const copy = async (what: 'paket' | 'korrektur', text: string) => {
    if (await copyText(text)) {
      setCopied(what)
      toast.success('In die Zwischenablage kopiert')
    } else {
      toast.error('Kopieren nicht möglich', 'Lade das Paket stattdessen als Datei herunter.')
    }
  }

  const canExport = mayExport && ack && (task !== 'scene' || !!sceneId) && (task !== 'chapter' || chapters.length > 0)

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      size="lg"
      title="Externer Chat"
      testId="external-chat-dialog"
      description="Für Chat-Modelle ohne API-Zugang: Paket erstellen, in einen Chat deiner Wahl kopieren, die JSON-Antwort hier einfügen. Hörwerk selbst sendet dabei nichts."
    >
      <div className="space-y-6">
        <RoleLimitNote projectId={projectId} version={version} />
        <section className="space-y-3" aria-labelledby={`${uid}-s1`}>
          <h3 id={`${uid}-s1`} className="font-display text-lg font-semibold">
            1. Paket erstellen
          </h3>
          {!isBible ? (
            <Field label="Aufgabe">
              {({ id }) => (
                <Select
                  id={id}
                  value={task}
                  onChange={(e) => {
                    setTask(e.target.value as ExternalTask)
                    setPkg(null)
                    setFailed(null)
                  }}
                  data-testid="external-task"
                >
                  <option value="outline">{EXTERNAL_TASK_LABEL.outline}</option>
                  <option value="chapter" disabled={!chapters.length}>
                    {EXTERNAL_TASK_LABEL.chapter}
                    {chapters.length ? '' : ' (erst Handlungsplan)'}
                  </option>
                  {sceneId ? <option value="scene">{EXTERNAL_TASK_LABEL.scene}</option> : null}
                </Select>
              )}
            </Field>
          ) : null}
          {task === 'chapter' && chapters.length ? (
            <>
              <Field label="Kapitel" help={openScenes.length ? `Noch nicht geschrieben: ${openScenes.join(', ')}` : 'Alle Szenen dieses Kapitels haben bereits Text.'}>
                {({ id, describedBy }) => (
                  <Select
                    id={id}
                    aria-describedby={describedBy}
                    value={chapter}
                    onChange={(e) => {
                      setChapter(Number(e.target.value))
                      setPkg(null)
                    }}
                    data-testid="external-chapter"
                  >
                    {chapters.map((c, i) => (
                      <option key={i} value={i}>
                        {i + 1}. {c.title} ({c.scenes.length} Szenen)
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Checkbox checked={allScenes} onCheckedChange={setAllScenes} label="Auch bereits geschriebene Szenen in das Paket aufnehmen" />
            </>
          ) : null}
          {task === 'scene' || isBible ? (
            <Field label="Zusätzliche Anweisung (optional)">
              {({ id }) => (
                <Textarea
                  id={id}
                  rows={2}
                  maxLength={1000}
                  value={instruction}
                  onChange={(e) => setInstruction(e.target.value)}
                  placeholder={isBible ? 'z. B. Figurenbeschreibungen ausführlicher' : 'z. B. mehr Spannung, kürzere Sätze'}
                />
              )}
            </Field>
          ) : null}
          <Notice tone="warning" title="Diese Daten stehen im Paket">
            <ul className="list-disc pl-4">
              {categories.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
            <p className="mt-1">
              Nie enthalten: Transkripte, Dateinamen, Audio, Stimmprofile oder Schlüssel – Hörwerk prüft das Paket vor der Ausgabe. Was du in einen
              externen Chat kopierst, verarbeitet dessen Anbieter nach eigenen Regeln.
            </p>
          </Notice>
          {!mayExport ? (
            <Notice tone="danger" title="Dein Konto darf keine Daten für externe Text-KI freigeben">
              Bitte die Administration um die Berechtigung „Externe Text-KI“ oder nutze die lokale Text-KI.
            </Notice>
          ) : null}
          <Checkbox checked={ack} onCheckedChange={setAck} label="Ich möchte diese Daten selbst in einen externen Chat kopieren." testId="external-ack" />
          <div className="flex flex-wrap gap-2">
            <Button
              icon={<FileCheck2 className="size-4" aria-hidden />}
              disabled={!canExport}
              loading={exportM.isPending}
              onClick={() => exportM.mutate()}
              data-testid="external-export"
            >
              Paket erstellen
            </Button>
            {pkg ? (
              <>
                <Button variant="secondary" icon={<Download className="size-4" aria-hidden />} onClick={() => downloadText(pkg.filename, pkg.markdown)} data-testid="external-download">
                  Als .md herunterladen
                </Button>
                <Button
                  variant="secondary"
                  icon={copied === 'paket' ? <CheckCircle2 className="size-4" aria-hidden /> : <ClipboardCopy className="size-4" aria-hidden />}
                  onClick={() => void copy('paket', pkg.markdown)}
                >
                  Kopieren
                </Button>
              </>
            ) : null}
          </div>
          {exportM.error ? <ErrorBox error={exportM.error} compact /> : null}
          {pkg ? (
            <p className="text-sm text-muted" role="status" data-testid="external-package-info">
              Paket „{pkg.filename}“ bereit ({Math.round(pkg.markdown.length / 1000)} k Zeichen
              {pkg.scene_ids.length ? `, Szenen ${pkg.scene_ids.join(', ')}` : ''}). Tipp: Bei kostenlosen Chats ist die Antwortlänge begrenzt –
              Teilergebnisse kannst du einzeln übernehmen.
            </p>
          ) : null}
        </section>

        <section className="space-y-3" aria-labelledby={`${uid}-s2`}>
          <h3 id={`${uid}-s2`} className="font-display text-lg font-semibold">
            2. Antwort einfügen
          </h3>
          <Field label="Antwort des Chats" help="Am besten nur den JSON-Block; Text davor oder danach wird ignoriert.">
            {({ id, describedBy }) => (
              <Textarea
                id={id}
                aria-describedby={describedBy}
                rows={8}
                value={reply}
                onChange={(e) => setReply(e.target.value)}
                className="font-mono text-xs"
                placeholder={'```json\n{ … }\n```'}
                data-testid="external-reply"
              />
            )}
          </Field>
          {task === 'chapter' ? (
            <Checkbox checked={replace} onCheckedChange={setReplace} label="Vorhandene Szenen ersetzen (manuell bearbeitete Blöcke bleiben erhalten)" />
          ) : null}
          <Button
            icon={<CheckCircle2 className="size-4" aria-hidden />}
            disabled={!reply.trim()}
            loading={importM.isPending}
            onClick={() => importM.mutate()}
            data-testid="external-import"
          >
            Prüfen und übernehmen
          </Button>
          {importM.error ? <ErrorBox error={importM.error} compact /> : null}
          {failed ? (
            <div data-testid="external-problems">
              <Notice
                tone="danger"
                title="Die Antwort wurde nicht übernommen"
                action={
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={copied === 'korrektur' ? <CheckCircle2 className="size-3.5" aria-hidden /> : <ClipboardCopy className="size-3.5" aria-hidden />}
                    onClick={() => void copy('korrektur', failed.correction_prompt)}
                  >
                    Korrektur-Prompt kopieren
                  </Button>
                }
              >
                <ul className="list-disc pl-4">
                  {failed.problems.map((p, i) => (
                    <li key={i}>{p}</li>
                  ))}
                </ul>
                <p className="mt-1">Kopiere den Korrektur-Prompt in denselben Chat und füge die neue Antwort hier ein.</p>
              </Notice>
            </div>
          ) : null}
        </section>
      </div>
    </Dialog>
  )
}
