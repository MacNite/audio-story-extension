import { useEffect, useLayoutEffect, useRef } from 'react'
import { usePlayer, usePlayerTime } from '../../../../components/player/PlayerContext'

/** Ruft `fn` bei jeder neuen Position auf – während der Wiedergabe je Bild, ohne React neu zu rendern. */
export function usePlayheadFrame(trackIds: string[], fn: (t: number | null) => void) {
  const player = usePlayer()
  const t = usePlayerTime()
  const mine = trackIds.some((id) => player.isCurrent(id))
  const cb = useRef(fn)
  useLayoutEffect(() => {
    cb.current = fn
    fn(mine ? (player.audio && player.playing ? player.audio.currentTime : t) : null)
  })
  const { audio, playing } = player
  useEffect(() => {
    if (!mine || !playing || !audio) return
    let id = requestAnimationFrame(function step() {
      cb.current(audio.currentTime)
      id = requestAnimationFrame(step)
    })
    return () => cancelAnimationFrame(id)
  }, [mine, playing, audio])
}
