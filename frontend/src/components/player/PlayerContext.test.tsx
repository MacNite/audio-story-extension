import { act, render, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PlayerProvider, usePlayer } from './PlayerContext'

const track = { id: 'source:q', url: '/api/x', title: 'Folge' }
const frames: FrameRequestCallback[] = []
let paused = true

function setup() {
  const { result } = renderHook(() => usePlayer(), { wrapper: ({ children }: { children: ReactNode }) => <PlayerProvider>{children}</PlayerProvider> })
  const el = document.querySelector('audio')!
  let time = 0
  Object.defineProperty(el, 'currentTime', { configurable: true, get: () => time, set: (t: number) => (time = t) })
  Object.defineProperty(el, 'paused', { configurable: true, get: () => paused })
  Object.defineProperty(el, 'duration', { configurable: true, get: () => 100 })
  const ready = () => act(() => void el.dispatchEvent(new Event('loadedmetadata')))
  /** Abspielposition setzen und das nächste Bild rechnen lassen */
  const at = (t: number) =>
    act(() => {
      time = t
      for (const f of frames.splice(0)) f(0)
    })
  return { player: () => result.current, el, ready, at }
}

beforeEach(() => {
  frames.length = 0
  paused = true
  vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f))
  vi.stubGlobal('cancelAnimationFrame', () => {})
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (this: HTMLMediaElement) {
    paused = false
    this.dispatchEvent(new Event('play'))
    return Promise.resolve()
  })
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function (this: HTMLMediaElement) {
    paused = true
    this.dispatchEvent(new Event('pause'))
  })
})

describe('Bereichswiedergabe', () => {
  it('spielt nicht zusammenhängende Stellen nacheinander und hält genau am Ende', () => {
    const p = setup()
    act(() => p.player().playRanges(track, [[10, 12], [20, 21]]))
    p.ready()
    expect(p.el.currentTime).toBe(10)
    p.at(11.9)
    expect(p.el.currentTime).toBe(11.9)
    p.at(12.01)
    expect(p.el.currentTime).toBe(20)
    p.at(21.02)
    expect(p.el.currentTime).toBe(21)
    expect(paused).toBe(true)
  })

  it('wiederholt, bis die Schleife endet oder abgebrochen wird', () => {
    const p = setup()
    act(() => p.player().playRanges(track, [[10, 12]], true))
    p.ready()
    p.at(12)
    expect(p.el.currentTime).toBe(10)
    expect(paused).toBe(false)
    act(() => p.player().stopRanges())
    expect(paused).toBe(true)
  })

  it('lässt gewöhnliches Abspielen von stopRanges unberührt', () => {
    const p = setup()
    act(() => p.player().load(track))
    p.ready()
    act(() => p.player().stopRanges())
    expect(paused).toBe(false)
  })
})

it('stellt genau ein Audioelement bereit', () => {
  render(<PlayerProvider>x</PlayerProvider>)
  expect(document.querySelectorAll('audio')).toHaveLength(1)
})
