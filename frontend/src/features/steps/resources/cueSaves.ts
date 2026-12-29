import { ApiError } from '../../../api/client'
import type { CueLayer } from '../../../api/resources'
import type { SaveActions } from '../../../lib/saveCoordinator'
import { isScriptSaveKey } from '../script/scriptLogic'

/** Anfang der Speicherschlüssel einer Ebene; dahinter steht die laufende Nummer der Änderung. */
export const cueSaveKey = (layer: CueLayer, versionId: string) => `cues:${layer}:${versionId}#`

/** Gehört der Schlüssel zu den Platzierungen genau dieser Skriptfassung (Schritt 5 oder 7)? */
export const isCueSaveKey = (versionId: string) => (key: string) =>
  key.startsWith(cueSaveKey('script', versionId)) || key.startsWith(cueSaveKey('production', versionId))

/** Vor dem Produzieren: Der Server friert den gespeicherten Stand ein. */
export async function flushCues(save: SaveActions, versionId: string): Promise<void> {
  if (await save.flushAll(isCueSaveKey(versionId))) return
  throw new ApiError(
    0,
    'Eine Änderung an den Audioressourcen ist nicht gespeichert.',
    'Bitte bei den Audioressourcen wiederholen oder verwerfen.',
  )
}

/** Vor einer Hörprobe: Auch gerade geänderter Text gehört dazu – sonst klingt sie nach dem Stand davor. */
export async function flushForPreview(save: SaveActions, versionId: string): Promise<void> {
  const cue = isCueSaveKey(versionId)
  if (await save.flushAll((key) => (key.startsWith('cues:') ? cue(key) : isScriptSaveKey(key)))) return
  throw new ApiError(
    0,
    'Eine Änderung am Skript oder an den Audioressourcen ist nicht gespeichert.',
    'Bitte die Änderung zuerst wiederholen oder verwerfen – sonst fehlt sie in der Hörprobe.',
  )
}
