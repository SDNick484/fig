// A made-up server for the tests of this folder: fetch answers by method and path.
import { vi } from 'vitest'
import type { Track } from '../api/types'

export interface Call {
  method: string
  path: string
  body: unknown
}

type Reply = { status?: number; body?: unknown }
type Handler = (call: Call) => Reply | Promise<Reply>

export function fakeServer(routes: Record<string, Handler>) {
  const calls: Call[] = []
  const fetch = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const call: Call = {
      method: init.method ?? 'GET',
      path: input as string,
      body: typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined,
    }
    calls.push(call)
    const handler = routes[`${call.method} ${call.path}`]
    if (!handler) throw new Error(`no route for ${call.method} ${call.path}`)
    const { status = 200, body } = await handler(call)
    if (status === 204) return new Response(null, { status })
    return new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetch)
  return { calls, routes, sent: (key: string) => calls.filter((c) => `${c.method} ${c.path}` === key) }
}

/** A reply that waits to be given. */
export function held() {
  let give!: (reply: Reply) => void
  const reply = new Promise<Reply>((resolve) => (give = resolve))
  return { handler: () => reply, give }
}

export function track(id: number, title: string, artist = 'Sam'): Track {
  return {
    id,
    title,
    artist,
    albumArtist: artist,
    album: 'An album',
    year: 2001,
    genre: '',
    composer: '',
    trackNo: id,
    discNo: null,
    lengthMs: 200_000,
    codec: 'flac',
    bitrate: 900,
    missing: false,
    stats: {
      playCount: 0,
      skipCount: 0,
      score: null,
      rating: null,
      firstPlayed: null,
      lastPlayed: null,
    },
  }
}
