import { useSortable } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, GripVertical, Hand, Music, MoreHorizontal, Pause, Play, Plus, Trash2, Volume2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { media, scriptApi, type BlockPatch } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Asset, Role, ScriptBlock, ScriptChapter, ScriptVersionDetail, Voice } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { Input, Select, Textarea } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from '../../../components/ui/Menu'
import { isActive, upsertJob, useJob } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { useSynced } from '../../../hooks/useSynced'
import { cn } from '../../../lib/cn'

/** Text-/Regiefeld mit Autospeichern (verzögert und beim Verlassen). */
function AutoText({
  value,
  onSave,
  className,
  rows,
  label,
  placeholder,
  readOnly,
  testId,
}: {
  value: string
  onSave: (v: string) => void
  className?: string
  rows: number
  label: string
  placeholder?: string
  readOnly: boolean
  testId?: string
}) {
  const [text, setText] = useSynced(value)
  const timer = useRef<number | null>(null)
  const latest = useRef(value)
  const commit = (v: string) => {
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = null
    if (v !== value) onSave(v)
  }
  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current)
    },
    [],
  )
  return (
    <Textarea
      value={text}
      readOnly={readOnly}
      rows={rows}
      aria-label={label}
      placeholder={placeholder}
      className={className}
      data-testid={testId}
      onChange={(e) => {
        setText(e.target.value)
        latest.current = e.target.value
        if (timer.current) window.clearTimeout(timer.current)
        timer.current = window.setTimeout(() => commit(latest.current), 1200)
      }}
      onBlur={(e) => commit(e.target.value)}
    />
  )
}

export function BlockCard({
  projectId,
  version,
  block,
  roles,
  voices,
  assets,
  chapters,
  editable,
  dragDisabled,
}: {
  projectId: string
  version: ScriptVersionDetail
  block: ScriptBlock
  roles: Role[]
  voices: Voice[]
  assets: Asset[]
  chapters: ScriptChapter[]
  editable: boolean
  dragDisabled: boolean
}) {
  const qc = useQueryClient()
  const save = useSave()
  const player = usePlayer()
  const { setNodeRef, attributes, listeners, transform, transition, isDragging } = useSortable({
    id: block.id,
    disabled: !editable || dragDisabled,
  })
  const role = roles.find((r) => r.id === block.role_id)
  const [jobId, setJobId] = useState<string | null>(null)
  const job = useJob(jobId).data
  const vkey = qk.scriptVersion(projectId, version.id)

  const patch = (body: BlockPatch, key: string) =>
    void save.run(`block:${block.id}:${key}`, async () => {
      const updated = await scriptApi.patchBlock(block.id, body)
      qc.setQueryData<ScriptVersionDetail>(vkey, (prev) =>
        prev ? { ...prev, blocks: prev.blocks.map((b) => (b.id === updated.id ? updated : b)) } : prev,
      )
      // Statistik (Wörter, Laufzeit, Besetzung) aktualisieren
      void qc.invalidateQueries({ queryKey: vkey })
    })

  const preview = useMutation({
    mutationFn: () => scriptApi.previewBlock(block.id),
    onSuccess: (j) => {
      upsertJob(qc, j)
      setJobId(j.id)
    },
  })
  const previewTrack =
    job?.status === 'succeeded'
      ? { id: `block:${job.id}`, url: media.jobResult(job.id), title: `Vorschau – ${role?.name ?? 'Block'}`, subtitle: block.text.slice(0, 80) }
      : null
  useEffect(() => {
    if (previewTrack && jobId) player.load(previewTrack, { autoplay: true })
    // nur beim Fertigwerden eines neuen Vorschauauftrags abspielen
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewTrack?.id])

  const remove = useMutation({
    mutationFn: () => scriptApi.deleteBlock(block.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: vkey }),
  })
  const addAfter = useMutation({
    mutationFn: () => scriptApi.addBlock(version.id, { chapter_id: block.chapter_id, after_block_id: block.id, role_id: block.role_id }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: vkey }),
  })
  const moveTo = useMutation({
    mutationFn: (chapterId: string) => scriptApi.moveBlock(version.id, block.id, chapterId, 100000),
    onSuccess: () => void qc.invalidateQueries({ queryKey: vkey }),
  })

  const sfxAssets = assets.filter((a) => a.kind === 'sfx')
  const musicAssets = assets.filter((a) => a.kind === 'music')
  const color = role?.color ?? '#7a7f87'
  const style = { transform: CSS.Transform.toString(transform), transition }

  return (
    <li
      ref={setNodeRef}
      style={{ ...style, borderLeftColor: color }}
      className={cn('rounded-xl border border-l-4 border-line bg-surface-1 shadow-sm', isDragging && 'z-10 opacity-80 shadow-card')}
      data-testid="script-block"
      data-block-id={block.id}
      data-manual={block.manual || undefined}
    >
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        {editable && !dragDisabled ? (
          <button
            type="button"
            className="cursor-grab touch-none rounded-md p-1 text-subtle hover:bg-surface-3 hover:text-fg active:cursor-grabbing"
            aria-label="Block verschieben (Leertaste, dann Pfeiltasten)"
            {...attributes}
            {...listeners}
          >
            <GripVertical className="size-4" aria-hidden />
          </button>
        ) : null}
        <span className="size-2.5 rounded-full" style={{ backgroundColor: color }} aria-hidden />
        <Select
          value={block.role_id ?? ''}
          disabled={!editable}
          onChange={(e) => patch({ role_id: e.target.value }, 'role')}
          className="h-8 w-auto py-0 text-sm font-semibold"
          aria-label="Rolle"
        >
          {!block.role_id ? <option value="">Ohne Rolle</option> : null}
          {roles.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </Select>
        <Select
          value={block.voice_id ?? ''}
          disabled={!editable}
          onChange={(e) => (e.target.value ? patch({ voice_id: e.target.value }, 'voice') : patch({ clear_voice: true }, 'voice'))}
          className="h-8 w-auto py-0 text-xs"
          aria-label="Stimme (optional abweichend)"
          title="Optional: abweichende Ausgabestimme nur für diesen Block"
        >
          <option value="">Stimme der Rolle</option>
          {voices.map((v) => (
            <option key={v.id} value={v.id}>
              {v.name}
              {v.locked ? ' (gesperrt)' : ''}
            </option>
          ))}
        </Select>
        {block.manual ? (
          <Badge tone="info" icon={<Hand className="size-3" aria-hidden />} title="Manuell bearbeitet – bleibt beim Neuschreiben der Szene erhalten">
            Manuell
          </Badge>
        ) : null}
        <span className="ml-auto text-xs text-subtle">{block.words} Wörter</span>
        <IconButton
          size="sm"
          label="Block anhören (Vorschau)"
          loading={preview.isPending || isActive(job)}
          onClick={() => (previewTrack && player.isCurrent(previewTrack.id) && player.playing ? player.pause() : preview.mutate())}
        >
          {previewTrack && player.isCurrent(previewTrack.id) && player.playing ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
        </IconButton>
        {editable ? (
          <Menu>
            <MenuTrigger asChild>
              <IconButton size="sm" label="Blockaktionen">
                <MoreHorizontal className="size-4" aria-hidden />
              </IconButton>
            </MenuTrigger>
            <MenuContent>
              <MenuItem icon={<Plus className="size-4" aria-hidden />} onSelect={() => addAfter.mutate()}>
                Block darunter einfügen
              </MenuItem>
              {chapters.length > 1 ? (
                <>
                  <MenuSeparator />
                  <MenuLabel>In Kapitel verschieben</MenuLabel>
                  {chapters
                    .filter((c) => c.id !== block.chapter_id)
                    .map((c) => (
                      <MenuItem key={c.id} onSelect={() => moveTo.mutate(c.id)}>
                        {c.idx + 1}. {c.title}
                      </MenuItem>
                    ))}
                </>
              ) : null}
              <MenuSeparator />
              <MenuItem danger icon={<Trash2 className="size-4" aria-hidden />} onSelect={() => remove.mutate()}>
                Block löschen
              </MenuItem>
            </MenuContent>
          </Menu>
        ) : null}
      </div>
      <div className="space-y-2 p-3">
        <AutoText
          value={block.text}
          onSave={(v) => patch({ text: v }, 'text')}
          rows={Math.max(2, Math.ceil(block.text.length / 95))}
          label={`Gesprochener Text (${role?.name ?? 'ohne Rolle'})`}
          readOnly={!editable}
          className="min-h-[3rem] border-transparent bg-transparent px-1 text-[0.98rem] leading-relaxed focus:border-line-strong focus:bg-surface-2"
          testId="block-text"
        />
        {block.has_bracket_direction ? (
          <p className="flex items-center gap-1.5 text-xs text-warning">
            <AlertTriangle className="size-3.5" aria-hidden /> Text enthält [eckige Klammern] – sie werden nicht gesprochen. Regie gehört ins
            Regiefeld.
          </p>
        ) : null}
        <div className="hw-direction rounded-lg px-3 py-2">
          <p className="mb-1 text-[0.7rem] font-semibold tracking-wide uppercase">Regie (wird nicht gesprochen)</p>
          <AutoText
            value={block.direction}
            onSave={(v) => patch({ direction: v }, 'direction')}
            rows={1}
            label="Regie (wird nicht gesprochen)"
            placeholder={editable ? 'z. B. flüsternd, außer Atem …' : '–'}
            readOnly={!editable}
            className="min-h-[2rem] border-transparent bg-transparent px-0 py-0 text-sm italic focus:bg-surface-1/60"
            testId="block-direction"
          />
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <label className="flex items-center gap-1.5">
            <span className="text-muted">Pause danach</span>
            <Input
              type="number"
              min={0}
              max={20000}
              step={100}
              defaultValue={block.pause_ms}
              key={`pause-${block.pause_ms}`}
              readOnly={!editable}
              onBlur={(e) => {
                const v = Math.max(0, Math.min(20000, Math.round(Number(e.target.value) || 0)))
                if (v !== block.pause_ms) patch({ pause_ms: v }, 'pause')
              }}
              className="h-7 w-20 px-2 py-0 text-xs"
              aria-label="Pause nach dem Block in Millisekunden"
            />
            <span className="text-muted">ms</span>
          </label>
          {block.sfx.map((s, i) => {
            const a = assets.find((x) => x.id === s.asset_id)
            return (
              <span key={`${s.asset_id}-${i}`} className="inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 px-2 py-0.5">
                <Volume2 className="size-3" aria-hidden />
                {a?.name ?? 'Geräusch'} @ {s.offset_ms ?? 0} ms
                {editable ? (
                  <button
                    type="button"
                    className="rounded p-0.5 hover:bg-surface-3"
                    aria-label={`Geräusch ${a?.name ?? ''} entfernen`}
                    onClick={() => patch({ sfx: block.sfx.filter((_, j) => j !== i) }, 'sfx')}
                  >
                    <X className="size-3" aria-hidden />
                  </button>
                ) : null}
              </span>
            )
          })}
          {block.music ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 px-2 py-0.5">
              <Music className="size-3" aria-hidden />
              {block.music.stop ? 'Musik stoppen' : (assets.find((x) => x.id === block.music?.asset_id)?.name ?? 'Musik')}
              {editable ? (
                <button type="button" className="rounded p-0.5 hover:bg-surface-3" aria-label="Musik entfernen" onClick={() => patch({ clear_music: true }, 'music')}>
                  <X className="size-3" aria-hidden />
                </button>
              ) : null}
            </span>
          ) : null}
          {editable && (sfxAssets.length || musicAssets.length) ? (
            <Menu>
              <MenuTrigger asChild>
                <Button size="sm" variant="ghost" icon={<Plus className="size-3" aria-hidden />} className="h-7">
                  Klang
                </Button>
              </MenuTrigger>
              <MenuContent align="start">
                {sfxAssets.length ? <MenuLabel>Geräusch (am Blockanfang)</MenuLabel> : null}
                {sfxAssets.map((a) => (
                  <MenuItem key={a.id} icon={<Volume2 className="size-4" aria-hidden />} onSelect={() => patch({ sfx: [...block.sfx, { asset_id: a.id, offset_ms: 0 }] }, 'sfx')}>
                    {a.name}
                  </MenuItem>
                ))}
                {musicAssets.length ? <MenuLabel>Musik ab hier</MenuLabel> : null}
                {musicAssets.map((a) => (
                  <MenuItem key={a.id} icon={<Music className="size-4" aria-hidden />} onSelect={() => patch({ music: { asset_id: a.id } }, 'music')}>
                    {a.name}
                  </MenuItem>
                ))}
                {musicAssets.length ? (
                  <MenuItem icon={<X className="size-4" aria-hidden />} onSelect={() => patch({ music: { stop: true } }, 'music')}>
                    Musik hier stoppen
                  </MenuItem>
                ) : null}
              </MenuContent>
            </Menu>
          ) : null}
        </div>
        {job && (isActive(job) || job.status === 'failed') ? <InlineJob job={job} /> : null}
        {preview.error ? <p className="text-xs text-danger">{(preview.error as Error).message}</p> : null}
      </div>
    </li>
  )
}
