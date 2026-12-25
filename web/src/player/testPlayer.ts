// Test helper: a player on the real engine, with a fake audio element and a fake server.
import { vi } from 'vitest'
import { ApiError, loginNeeded, profileId } from '../api/client'
import type { PlayEvent, Track } from '../api/types'
import type { RequestInit, Timers } from '../listening/outbox'
import { fakePage, fakeStore, timers } from '../listening/testing'
import { track } from '../playlist/fixtures'
import { deviceSettings } from './commands'
import { createPlayer, type Player } from './createPlayer'
import { createEngine } from './engine'
import { FakeAudio, settled } from './fakeAudio'
import type { PrepareBody } from './prepare'

export interface Call extends RequestInit {
  path: string
}

/** The body of POST /api/smart/{id}/next, and of POST /api/similar/next. */
export interface NextBody {
  count: number
  upcoming: number[]
  recent: number[]
  /** For similar songs only. */
  seeds?: number[]
  skipped?: number[]
}

const asksForSongs = (path: string) => path.startsWith('/api/smart/') || path === '/api/similar/next'

export const errors = {
  missing: () => new ApiError('not_found', 404, 'No such file'),
  login: () => {
    loginNeeded.value = true
    return new ApiError('login_needed', 401, 'Sign in again')
  },
  network: () => new ApiError('network', 0, 'The server cannot be reached'),
}

export const ready = (id: number, kind = 'original') => ({
  status: 'ready',
  url: `/api/stream/${id}/${kind}`,
  mime: 'audio/mpeg',
  bytes: 4,
})

interface SetupOptions {
  profile?: number | null
  storage?: ReturnType<typeof fakeStore>
  /** What the server has, by profile. */
  states?: Map<number, unknown>
  /** Answers before anything else. Undefined leaves it to the usual answer. */
  handle?: (call: Call) => unknown
  /** A second element, as on a computer. */
  spare?: FakeAudio
  /** For the player itself. The engine keeps the usual ones. */
  timers?: Timers
}

export function setup(options: SetupOptions = {}) {
  const { profile = 1, storage = fakeStore(), states = new Map<number, unknown>() } = options
  const audio = new FakeAudio()
  const page = fakePage()
  const calls: Call[] = []
  const events: { profileId: number; event: PlayEvent }[] = []
  const library = new Map<number, Track>()
  for (let id = 1; id <= 40; id++) library.set(id, track(id))
  /** Answers for prepare by track id: a value, an Error to throw, or a function of the body. */
  const prepares = new Map<number, unknown>()
  /** What the server picks for an endless list. */
  const picks: { next: (body: NextBody) => unknown } = { next: () => ({ trackIds: [] }) }
  const net = { handle: options.handle ?? (() => undefined) }

  async function request(path: string, init: RequestInit): Promise<unknown> {
    const call = { path, ...init }
    calls.push(call)
    const own = await net.handle(call)
    if (own instanceof Error) throw own
    if (own !== undefined) return own
    if (path.startsWith('/api/tracks')) {
      const ids = path.split('=')[1]!.split(',').map(Number)
      return { tracks: ids.flatMap((id) => library.get(id) ?? []) }
    }
    if (path === '/api/events') {
      const sent = (init.body as { events: PlayEvent[] }).events
      events.push(...sent.map((event) => ({ profileId: init.profileId, event })))
      return { accepted: sent.map((event) => event.id) }
    }
    if (path === '/api/device/state') {
      if (init.method === 'GET') return states.get(init.profileId) ?? null
      states.set(init.profileId, init.body)
      return undefined
    }
    if (asksForSongs(path)) {
      const answer = await picks.next(init.body as NextBody)
      if (answer instanceof Error) throw answer
      return answer
    }
    const id = Number(path.split('/')[3])
    let answer = prepares.get(id)
    if (typeof answer === 'function') answer = (answer as (body: PrepareBody) => unknown)(init.body as PrepareBody)
    answer = await answer
    if (answer instanceof Error) throw answer
    return answer ?? ready(id)
  }

  const blobs = { fetch: vi.fn(() => Promise.resolve(new Response('data', { status: 206 }))), made: 0 }
  const engine = createEngine({
    audio: audio.element,
    spare: options.spare?.element,
    fetch: blobs.fetch as unknown as typeof fetch,
    createObjectURL: () => `blob:${++blobs.made}`,
    revokeObjectURL: () => {},
    network: page.window,
  })
  const unlock = vi.fn()
  profileId.value = profile
  const player: Player & { dispose(): void } = createPlayer({
    engine,
    unlock,
    request,
    storage,
    page,
    timers: options.timers ?? timers,
    playable: () => ['mp3', 'flac'],
  })

  /** Fills the playlist. */
  async function list(...ids: number[]) {
    player.dispatch({ type: 'append', trackIds: ids })
    await settled()
  }
  const keys = () => player.working.value.rows.map((row) => row.key)
  return {
    audio, page, calls, events, library, prepares, picks, net, engine, unlock, player, storage, states,
    key: (index: number) => keys()[index]!,
    /** The requests for more songs. */
    asked: () =>
      calls.filter(({ path }) => asksForSongs(path)).map(({ body }) => body as NextBody),
    /** The track that is current in the playlist. */
    current: () => {
      const { rows, current } = player.working.value
      return rows.find((row) => row.key === current)?.trackId ?? null
    },
    /** What the audio element was given last. */
    source: () => audio.src,
    prepared: (next: boolean) =>
      calls.flatMap(({ path, body }) =>
        path.endsWith('/prepare') && (body as PrepareBody).next === next ? [Number(path.split('/')[3])] : [],
      ),
    bodies: (id: number) =>
      calls.filter(({ path }) => path === `/api/stream/${id}/prepare`).map(({ body }) => body as PrepareBody),
    /** An answer to prepare that the test gives when it wants. */
    hold: (id: number) => {
      let answer: (value: unknown) => void = () => {}
      prepares.set(id, new Promise((resolve) => (answer = resolve)))
      return async (value: unknown = ready(id)) => {
        answer(value)
        await settled()
      }
    },
    list,
    /** Fills the playlist and plays its first row until it is heard. */
    playing: async (...ids: number[]) => {
      await list(...ids)
      player.playRow(keys()[0]!)
      await settled()
      await audio.ready(200)
      await settled()
    },
    /** Music is heard for this long. */
    hear: async (seconds: number) => {
      for (let left = seconds; left > 0; left -= 1) {
        await vi.advanceTimersByTimeAsync(1000 * Math.min(1, left))
        audio.advance(Math.min(1, left))
      }
      await settled()
    },
  }
}

export type Setup = ReturnType<typeof setup>

export function resetPlayer(): void {
  profileId.value = null
  loginNeeded.value = false
  deviceSettings.value = { quality: 'auto', shared: false, lastPlayedAt: null, theme: 'auto' }
}
