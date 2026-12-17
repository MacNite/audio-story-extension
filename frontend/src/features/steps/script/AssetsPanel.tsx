import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Music, Pause, Play, Trash2, Upload, Volume2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { media, scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Field, Input, Segmented } from '../../../components/ui/Field'
import { formatDuration } from '../../../lib/format'
import { isAllowedAudio } from '../../../lib/upload'

/** Musik & Geräusche: eigene oder lizenzierte Dateien mit Herkunftsangabe. */
export function AssetsPanel({ projectId }: { projectId: string }) {
  const qc = useQueryClient()
  const player = usePlayer()
  const assets = useQuery({ queryKey: qk.assets(projectId), queryFn: () => scriptApi.assets(projectId) })
  const [kind, setKind] = useState<'sfx' | 'music'>('sfx')
  const [license, setLicense] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [del, setDel] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const upload = useMutation({
    mutationFn: () => scriptApi.uploadAsset(projectId, file as File, kind, license.trim()),
    onSuccess: () => {
      setFile(null)
      setLicense('')
      void qc.invalidateQueries({ queryKey: qk.assets(projectId) })
    },
  })
  const bad = file && !isAllowedAudio(file.name)
  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface-1 p-4 text-sm" aria-labelledby="assets-title">
      <h3 id="assets-title" className="flex items-center gap-2 font-semibold">
        <Music className="size-4 text-info" aria-hidden /> Musik & Geräusche
      </h3>
      {assets.error ? <ErrorBox error={assets.error} compact /> : null}
      <ul className="space-y-1.5">
        {(assets.data ?? []).map((a) => {
          const track = { id: `asset:${a.id}`, url: media.asset(a.id), title: a.name, subtitle: a.license_note }
          const on = player.isCurrent(track.id) && player.playing
          return (
            <li key={a.id} className="flex items-center gap-2">
              <IconButton size="sm" label={on ? `${a.name} anhalten` : `${a.name} anhören`} onClick={() => (on ? player.pause() : player.load(track, { autoplay: true }))}>
                {on ? <Pause className="size-3.5" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
              </IconButton>
              {a.kind === 'music' ? <Music className="size-3.5 text-muted" aria-label="Musik" /> : <Volume2 className="size-3.5 text-muted" aria-label="Geräusch" />}
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{a.name}</p>
                <p className="truncate text-xs text-subtle">
                  {formatDuration(a.duration)} · {a.license_note}
                </p>
              </div>
              <IconButton size="sm" label={`${a.name} löschen`} onClick={() => setDel(a.id)}>
                <Trash2 className="size-3.5" aria-hidden />
              </IconButton>
            </li>
          )
        })}
        {assets.data && !assets.data.length ? <li className="text-muted">Noch keine Dateien.</li> : null}
      </ul>
      <form
        className="space-y-2 border-t border-line pt-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (file && !bad && license.trim().length >= 3) upload.mutate()
        }}
      >
        <Segmented<'sfx' | 'music'>
          size="sm"
          label="Art der Datei"
          value={kind}
          onChange={setKind}
          options={[
            { value: 'sfx', label: 'Geräusch' },
            { value: 'music', label: 'Musik' },
          ]}
        />
        <div className="flex items-center gap-2">
          <Button size="sm" icon={<Upload className="size-3.5" aria-hidden />} onClick={() => fileRef.current?.click()}>
            Datei wählen
          </Button>
          <span className="min-w-0 flex-1 truncate text-xs text-muted">{file?.name ?? 'MP3, M4A, WAV, FLAC, OGG'}</span>
          <input
            ref={fileRef}
            type="file"
            accept=".mp3,.m4a,.wav,.flac,.ogg,audio/*"
            className="hidden"
            aria-label="Musik- oder Geräuschdatei wählen"
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null)
              e.target.value = ''
            }}
          />
        </div>
        {bad ? <p className="text-xs text-danger">Nur MP3, M4A, WAV, FLAC oder OGG.</p> : null}
        <Field label="Herkunft / Lizenz" help="Pflichtangabe, z. B. „eigene Aufnahme“ oder „CC BY 4.0, Name“.">
          {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={license} onChange={(e) => setLicense(e.target.value)} />}
        </Field>
        <Button type="submit" size="sm" variant="secondary" disabled={!file || !!bad || license.trim().length < 3} loading={upload.isPending}>
          Hochladen
        </Button>
        {upload.error ? <ErrorBox error={upload.error} compact /> : null}
      </form>
      <ConfirmDialog
        open={!!del}
        onOpenChange={(o) => !o && setDel(null)}
        title="Datei löschen?"
        confirmLabel="Löschen"
        danger
        onConfirm={async () => {
          if (!del) return
          await scriptApi.deleteAsset(del)
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
        }}
      >
        <p>Blöcke, die diese Datei verwenden, spielen sie danach nicht mehr ab.</p>
      </ConfirmDialog>
    </section>
  )
}
