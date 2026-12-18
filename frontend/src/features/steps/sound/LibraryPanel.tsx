import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BadgeCheck, Eraser, ShieldCheck, Trash2, Upload, UsersRound } from 'lucide-react'
import { useRef, useState } from 'react'
import { soundApi, soundKeys, type LibraryAsset, type LibraryKind, type SoundOverview } from '../../../api/sound'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { formatBytes, plural } from '../../../lib/format'
import { PreviewButton } from './PreviewButton'
import { licenseTone, providerLabel } from './soundLogic'

const KIND_LABEL: Record<LibraryKind, string> = {
  effect: 'Geräusch',
  foley: 'Foley',
  ambience: 'Atmosphäre',
  music: 'Musik',
}

const UPLOAD_LICENSES = ['own', 'cc0', 'pdm', 'by', 'by-sa', 'by-nc', 'by-nc-sa', 'other'] as const

/** Geräuschbibliothek: lokale und importierte Dateien mit Herkunft, Lizenz, Nutzung und Prüfstatus. */
export function LibraryPanel({ projectId, overview }: { projectId: string; overview: SoundOverview }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [license, setLicense] = useState('')
  const [mine, setMine] = useState(false)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [editing, setEditing] = useState<LibraryAsset | null>(null)
  const [deleting, setDeleting] = useState<LibraryAsset | null>(null)
  const query = { q, kind, license, mine }
  const list = useQuery({ queryKey: soundKeys.library(query), queryFn: () => soundApi.library(query) })
  const stats = useQuery({ queryKey: soundKeys.libraryStats, queryFn: soundApi.libraryStats })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: soundKeys.libraryAll })
    void qc.invalidateQueries({ queryKey: soundKeys.libraryStats })
    void qc.invalidateQueries({ queryKey: ['p', projectId] })
  }
  const cleanup = useMutation({
    mutationFn: soundApi.cleanup,
    onSuccess: (r) => {
      refresh()
      toast.success('Aufgeräumt', Object.entries(r).map(([k, v]) => `${k}: ${v}`).join(' · '))
    },
  })
  const verify = useMutation({
    mutationFn: (id: string) => soundApi.verifyAsset(id),
    onSuccess: (a) => {
      refresh()
      toast.success(a.status === 'ok' ? 'Datei geprüft – in Ordnung' : 'Datei fehlerhaft', a.status === 'ok' ? undefined : a.status)
    },
  })

  return (
    <section className="space-y-4" aria-labelledby="sound-library" data-testid="sound-library">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="sound-library" className="mr-auto font-display text-lg font-semibold">
          Bibliothek
        </h2>
        {stats.data ? (
          <span className="text-xs text-muted">
            {plural(stats.data.count, 'Datei', 'Dateien')} · {formatBytes(stats.data.bytes)} von {formatBytes(stats.data.limit_bytes)}
          </span>
        ) : null}
        <Button size="sm" variant="ghost" icon={<Eraser className="size-3.5" aria-hidden />} loading={cleanup.isPending} onClick={() => cleanup.mutate()}>
          Aufräumen
        </Button>
        <Button size="sm" variant="primary" icon={<Upload className="size-3.5" aria-hidden />} onClick={() => setUploadOpen(true)} data-testid="open-upload">
          Eigenes Geräusch hochladen
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Bibliothek durchsuchen" placeholder="Suchen (Titel, Beschreibung, Urheber)" value={q} onChange={(e) => setQ(e.target.value)} className="w-64 max-w-full" />
        <Select aria-label="Art" value={kind} onChange={(e) => setKind(e.target.value)} className="w-auto">
          <option value="">Alle Arten</option>
          {Object.entries(KIND_LABEL).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </Select>
        <Select aria-label="Lizenz" value={license} onChange={(e) => setLicense(e.target.value)} className="w-auto">
          <option value="">Alle Lizenzen</option>
          {overview.licenses.map((l) => (
            <option key={l.code} value={l.code}>
              {l.label}
            </option>
          ))}
        </Select>
        <Checkbox checked={mine} onCheckedChange={setMine} label="Nur eigene" />
      </div>
      {list.error ? <ErrorBox error={list.error} onRetry={() => void list.refetch()} /> : null}
      {list.isPending ? (
        <Spinner />
      ) : list.data?.items.length ? (
        <ul className="grid gap-2 md:grid-cols-2" data-testid="library-list">
          {list.data.items.map((a) => (
            <li key={a.id} className="hw-card flex items-start gap-3 p-3" data-testid="library-item" data-provider={a.provider}>
              <PreviewButton url={soundApi.assetAudioUrl(a.id)} label={a.title} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold">{a.title}</p>
                <p className="text-xs text-muted">
                  {KIND_LABEL[a.kind]} · {providerLabel(a.provider)}
                  {a.author ? ` · ${a.author}` : ''} · {a.duration_s ? `${a.duration_s.toFixed(1).replace('.', ',')} s` : '–'} · {formatBytes(a.size_bytes)}
                  {a.quality === 'preview' ? ' · Vorschauqualität' : ''}
                </p>
                <div className="mt-1 flex flex-wrap gap-1">
                  <Badge tone={licenseTone(a.license_code)}>{a.license_label}</Badge>
                  {a.license_confirmed ? (
                    <Badge tone="success" icon={<ShieldCheck className="size-3" aria-hidden />}>
                      Lizenz bestätigt
                    </Badge>
                  ) : a.license_code === 'other' || a.license_code === 'unknown' ? (
                    <Badge tone="warning">Lizenz ungeprüft</Badge>
                  ) : null}
                  {a.visibility === 'shared' ? (
                    <Badge icon={<UsersRound className="size-3" aria-hidden />}>für alle</Badge>
                  ) : (
                    <Badge>privat</Badge>
                  )}
                  {a.status !== 'ok' ? <Badge tone="danger">{a.status}</Badge> : null}
                  {a.loopable ? <Badge>loopbar</Badge> : null}
                </div>
                {a.attribution ? <p className="mt-1 line-clamp-2 text-xs text-subtle">{a.attribution}</p> : null}
              </div>
              <div className="flex flex-col gap-1">
                <IconButton label={`Datei „${a.title}“ prüfen`} size="sm" onClick={() => verify.mutate(a.id)}>
                  <BadgeCheck className="size-4" aria-hidden />
                </IconButton>
                {a.can_edit ? (
                  <>
                    <Button size="sm" variant="ghost" onClick={() => setEditing(a)}>
                      Bearbeiten
                    </Button>
                    <IconButton label={`„${a.title}“ löschen`} size="sm" onClick={() => setDeleting(a)}>
                      <Trash2 className="size-4" aria-hidden />
                    </IconButton>
                  </>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState title="Keine Geräusche gefunden">
          Lade eigene Geräusche hoch oder importiere Treffer aus der Suche (nach Online-Freigabe).
        </EmptyState>
      )}
      {list.data && list.data.total > list.data.items.length ? (
        <p className="text-xs text-muted">
          {list.data.items.length} von {list.data.total} angezeigt – Suche eingrenzen, um weitere zu finden.
        </p>
      ) : null}
      {uploadOpen ? <UploadDialog overview={overview} onClose={() => setUploadOpen(false)} onDone={refresh} /> : null}
      {editing ? <AssetDialog asset={editing} overview={overview} onClose={() => setEditing(null)} onDone={refresh} /> : null}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(o) => (o ? null : setDeleting(null))}
        title="Geräusch löschen?"
        confirmLabel="Löschen"
        danger
        onConfirm={async () => {
          if (!deleting) return
          await soundApi.deleteAsset(deleting.id)
          refresh()
          toast.success('Geräusch gelöscht')
        }}
      >
        „{deleting?.title}“ wird aus der Bibliothek entfernt. Wird es noch in einem Vertonungsplan verwendet, lehnt der
        Server das Löschen ab.
      </ConfirmDialog>
    </section>
  )
}

function UploadDialog({ overview, onClose, onDone }: { overview: SoundOverview; onClose: () => void; onDone: () => void }) {
  const toast = useToast()
  const fileRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [license, setLicense] = useState<(typeof UPLOAD_LICENSES)[number]>('own')
  const [author, setAuthor] = useState('')
  const [source, setSource] = useState('')
  const [kind, setKind] = useState<LibraryKind>('effect')
  const [loopable, setLoopable] = useState(false)
  const [tags, setTags] = useState('')
  const [shared, setShared] = useState(false)
  const [rights, setRights] = useState(false)
  const label = (code: string) => overview.licenses.find((l) => l.code === code)?.label ?? code
  const needsAuthor = !!overview.licenses.find((l) => l.code === license)?.attribution
  const m = useMutation({
    mutationFn: () =>
      soundApi.upload(file as File, {
        title: title.trim(),
        license_code: license,
        author: author.trim(),
        source_url: source.trim(),
        kind,
        loopable,
        tags,
        visibility: shared ? 'shared' : 'private',
        rights_confirmed: rights,
      }),
    onSuccess: () => {
      onDone()
      toast.success('Geräusch hochgeladen und geprüft')
      onClose()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(o) => (o ? null : onClose())}
      title="Eigenes Geräusch hochladen"
      description="MP3, M4A, WAV, FLAC oder OGG. Die Datei wird serverseitig auf Format, Länge und Größe geprüft."
      testId="upload-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!file || !title.trim() || !rights || (needsAuthor && !author.trim())} onClick={() => m.mutate()} data-testid="upload-submit">
            Hochladen
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".mp3,.m4a,.wav,.flac,.ogg,.oga,audio/*"
            className="sr-only"
            data-testid="upload-file"
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null
              setFile(f)
              if (f && !title) setTitle(f.name.replace(/\.[^.]+$/, ''))
            }}
          />
          <Button onClick={() => fileRef.current?.click()} icon={<Upload className="size-4" aria-hidden />}>
            Datei wählen
          </Button>
          <span className="text-sm text-muted">{file ? `${file.name} (${formatBytes(file.size)})` : 'Keine Datei gewählt'}</span>
        </div>
        <Field label="Titel">{({ id }) => <Input id={id} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />}</Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Lizenz">
            {({ id }) => (
              <Select id={id} value={license} onChange={(e) => setLicense(e.target.value as (typeof UPLOAD_LICENSES)[number])} data-testid="upload-license">
                {UPLOAD_LICENSES.map((c) => (
                  <option key={c} value={c}>
                    {label(c)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Art">
            {({ id }) => (
              <Select id={id} value={kind} onChange={(e) => setKind(e.target.value as LibraryKind)}>
                {Object.entries(KIND_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={needsAuthor ? 'Urheber (Pflicht für Namensnennung)' : 'Urheber (optional)'}>
            {({ id }) => <Input id={id} value={author} maxLength={200} onChange={(e) => setAuthor(e.target.value)} />}
          </Field>
          <Field label="Quelle (URL, optional)">
            {({ id }) => <Input id={id} value={source} maxLength={500} onChange={(e) => setSource(e.target.value)} placeholder="https://…" />}
          </Field>
        </div>
        <Field label="Schlagwörter (kommagetrennt)">{({ id }) => <Input id={id} value={tags} onChange={(e) => setTags(e.target.value)} placeholder="tür, holz, knarren" />}</Field>
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <Checkbox checked={loopable} onCheckedChange={setLoopable} label="Nahtlos wiederholbar (Loop)" />
          <Checkbox checked={shared} onCheckedChange={setShared} label="Für alle Benutzer sichtbar" />
        </div>
        {license.includes('nc') ? (
          <Notice tone="warning">NC-Lizenzen werden in kommerziellen Projekten nie verwendet.</Notice>
        ) : null}
        <Checkbox
          checked={rights}
          onCheckedChange={setRights}
          testId="upload-rights"
          label="Ich bestätige, dass ich diese Datei unter der angegebenen Lizenz verwenden darf und die Angaben zu Urheber und Quelle stimmen."
        />
        {m.error ? <ErrorBox error={m.error} compact /> : null}
      </div>
    </Dialog>
  )
}

function AssetDialog({ asset, overview, onClose, onDone }: { asset: LibraryAsset; overview: SoundOverview; onClose: () => void; onDone: () => void }) {
  const toast = useToast()
  const editableLicense = asset.provider === 'upload'
  const [title, setTitle] = useState(asset.title)
  const [author, setAuthor] = useState(asset.author)
  const [license, setLicense] = useState(asset.license_code)
  const [loopable, setLoopable] = useState(asset.loopable)
  const [shared, setShared] = useState(asset.visibility === 'shared')
  const [confirm, setConfirm] = useState(false)
  const m = useMutation({
    mutationFn: () =>
      soundApi.patchAsset(asset.id, {
        title: title.trim(),
        loopable,
        visibility: shared ? 'shared' : 'private',
        ...(editableLicense ? { author: author.trim(), license_code: license } : {}),
        ...(confirm ? { confirm_license: true } : {}),
      }),
    onSuccess: () => {
      onDone()
      toast.success('Gespeichert')
      onClose()
    },
  })
  const asset_ = useQuery({ queryKey: ['sound-asset', asset.id], queryFn: () => soundApi.asset(asset.id) })
  return (
    <Dialog
      open
      onOpenChange={(o) => (o ? null : onClose())}
      title="Geräusch bearbeiten"
      description={`${providerLabel(asset.provider)}${asset.source_url ? ` · ${asset.source_url}` : ''}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!title.trim()} onClick={() => m.mutate()}>
            Speichern
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Titel">{({ id }) => <Input id={id} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />}</Field>
        {editableLicense ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Lizenz">
              {({ id }) => (
                <Select id={id} value={license} onChange={(e) => setLicense(e.target.value)}>
                  {UPLOAD_LICENSES.map((c) => (
                    <option key={c} value={c}>
                      {overview.licenses.find((l) => l.code === c)?.label ?? c}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Urheber">{({ id }) => <Input id={id} value={author} onChange={(e) => setAuthor(e.target.value)} />}</Field>
          </div>
        ) : (
          <p className="text-sm text-muted">
            Lizenz und Urheber stammen vom Anbieter ({asset.license_label}
            {asset.author ? `, ${asset.author}` : ''}) und sind nicht änderbar.
          </p>
        )}
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <Checkbox checked={loopable} onCheckedChange={setLoopable} label="Loopbar" />
          <Checkbox checked={shared} onCheckedChange={setShared} label="Für alle Benutzer sichtbar" />
        </div>
        {!asset.license_confirmed && asset.license_code !== 'unknown' ? (
          <Checkbox checked={confirm} onCheckedChange={setConfirm} label="Lizenz geprüft und bestätigt (z. B. bei „andere Lizenz“)" />
        ) : null}
        {asset.license_code === 'unknown' ? (
          <Notice tone="warning">Unbekannte Lizenzen können nicht bestätigt werden. Das Geräusch wird nicht verwendet.</Notice>
        ) : null}
        {asset_.data?.usage?.length ? (
          <div className="text-sm">
            <p className="font-semibold">Verwendung</p>
            <ul className="mt-1 list-disc pl-5 text-muted">
              {asset_.data.usage.map((u, i) => (
                <li key={i}>
                  {u.project_title}
                  {u.plan_number ? ` (Plan ${u.plan_number})` : ''}: {plural(u.events, 'Ereignis', 'Ereignisse')}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {m.error ? <ErrorBox error={m.error} compact /> : null}
      </div>
    </Dialog>
  )
}
