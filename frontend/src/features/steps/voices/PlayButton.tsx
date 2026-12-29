import { Pause, Play } from 'lucide-react'
import { usePlayer, type Track } from '../../../components/player/PlayerContext'
import { Button } from '../../../components/ui/Button'

export function PlayButton({ track, label, testId }: { track: Track; label: string; testId?: string }) {
  const player = usePlayer()
  const on = player.isCurrent(track.id) && player.playing
  return (
    <Button
      size="sm"
      variant="secondary"
      icon={on ? <Pause className="size-3.5" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
      onClick={() => (on ? player.pause() : player.load(track, { autoplay: true }))}
      data-testid={testId}
    >
      {label}
    </Button>
  )
}
