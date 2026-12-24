import { signal } from '@preact/signals'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Track } from '../api/types'
import { track } from '../playlist/fixtures'
import type { Shown } from './createPlayer'
import { connectMediaSession, connectTitle } from './mediaSession'
import { createTrackCache } from './tracks'

function setup() {
  const shown = signal<Shown | null>(null)
  const playing = signal(false)
  const position = signal({ positionMs: 0, lengthMs: 0 })
  const all = signal<ReadonlyMap<number, Track>>(new Map([[1, track(1, { artist: 'Sam', album: 'Harbor' })]]))
  const player = {
    shown, playing, position,
    tracks: { ...createTrackCache({ fetch: () => Promise.resolve([]), wait: () => Promise.resolve() }), all, get: (id: number) => all.value.get(id) },
    play: vi.fn(), pause: vi.fn(), previous: vi.fn(), next: vi.fn(), seek: vi.fn(),
  }
  const handlers = new Map<string, (details: { action: string; seekTime?: number }) => void>()
  const session = {
    metadata: null as { title: string; artwork: { src: string }[] } | null,
    playbackState: 'none',
    setPositionState: vi.fn(),
    setActionHandler: vi.fn((action: string, handler: () => void) => void handlers.set(action, handler)),
  }
  return { player, session, handlers, asSession: session as unknown as MediaSession }
}

let time = 0
let stops: (() => void)[] = []
const connect = (one: ReturnType<typeof setup>) =>
  void stops.push(connectMediaSession(one.player, one.asSession, () => time))

beforeEach(() => {
  time = 0
  vi.stubGlobal('MediaMetadata', class { constructor(init: object) { Object.assign(this, init) } })
})
afterEach(() => {
  for (const stop of stops) stop()
  stops = []
  vi.unstubAllGlobals()
})

test('the five actions', () => {
  const one = setup()
  connect(one)
  expect([...one.handlers.keys()]).toEqual(['play', 'pause', 'previoustrack', 'nexttrack', 'seekto'])
  for (const [action, handler] of one.handlers) handler({ action, seekTime: 12.5 })
  const { play, pause, previous, next, seek } = one.player
  for (const call of [play, pause, previous, next]) expect(call).toHaveBeenCalledOnce()
  expect(seek).toHaveBeenCalledExactlyOnceWith(12_500)
})

test('the song with its cover, and its state', () => {
  const one = setup()
  connect(one)
  one.player.shown.value = { trackId: 1, status: 'playing', message: null }
  one.player.playing.value = true
  expect(one.session.metadata).toMatchObject({ title: 'Song 1', artist: 'Sam', album: 'Harbor' })
  expect(one.session.metadata!.artwork.map(({ src }) => src)).toContain('/api/covers/1?size=300')
  expect(one.session.playbackState).toBe('playing')
  one.player.playing.value = false
  expect(one.session.playbackState).toBe('paused')
  one.player.shown.value = null
  expect(one.session.metadata).toBeNull()
  expect(one.session.playbackState).toBe('none')
})

test('the position is told when it is not where the system expects it, and only with valid values', () => {
  const one = setup()
  connect(one)
  const { setPositionState } = one.session
  one.player.shown.value = { trackId: 1, status: 'playing', message: null }
  one.player.playing.value = true
  expect(setPositionState).toHaveBeenLastCalledWith()
  one.player.position.value = { positionMs: 1000, lengthMs: 200_000 }
  expect(setPositionState).toHaveBeenLastCalledWith({ duration: 200, position: 1, playbackRate: 1 })
  setPositionState.mockClear()
  time = 5000
  one.player.position.value = { positionMs: 6100, lengthMs: 200_000 }
  expect(setPositionState).not.toHaveBeenCalled()
  one.player.position.value = { positionMs: 90_000, lengthMs: 200_000 }
  expect(setPositionState).toHaveBeenLastCalledWith({ duration: 200, position: 90, playbackRate: 1 })
  one.player.position.value = { positionMs: 201_000, lengthMs: 200_000 }
  expect(setPositionState).toHaveBeenLastCalledWith({ duration: 200, position: 200, playbackRate: 1 })
})

test('no Media Session, or half of one, is no error', () => {
  const one = setup()
  expect(() => connectMediaSession(one.player, undefined)()).not.toThrow()
  one.session.setActionHandler.mockImplementation(() => {
    throw new TypeError('Unknown action')
  })
  one.session.setPositionState.mockImplementation(() => {
    throw new TypeError('Bad value')
  })
  vi.stubGlobal('MediaMetadata', undefined)
  expect(() => {
    connect(one)
    one.player.shown.value = { trackId: 1, status: 'playing', message: null }
  }).not.toThrow()
})

test('the browser tab has the name of the song while there is one', () => {
  const one = setup()
  stops.push(connectTitle(one.player))
  expect(document.title).toBe('fig')
  one.player.shown.value = { trackId: 1, status: 'paused', message: null }
  expect(document.title).toBe('Song 1, Sam')
  one.player.shown.value = null
  expect(document.title).toBe('fig')
})
