// Made-up tracks, albums, and a fetch that answers by path, for the tests of this tab.
import { vi } from 'vitest'
import type { AlbumRef, Track, TrackStats } from '../../api/types'

export const stats = (part: Partial<TrackStats> = {}): TrackStats => ({
  playCount: 0,
  skipCount: 0,
  score: null,
  rating: null,
  firstPlayed: null,
  lastPlayed: null,
  ...part,
})

export const track = (id: number, part: Partial<Track> = {}): Track => ({
  id,
  title: `Song ${id}`,
  artist: 'The Examples',
  albumArtist: 'The Examples',
  album: 'First Record',
  year: 2001,
  genre: '',
  composer: '',
  trackNo: id,
  discNo: 1,
  lengthMs: 200_000,
  codec: 'flac',
  bitrate: 900,
  missing: false,
  stats: stats(),
  ...part,
})

export const album = (coverTrackId: number, part: Partial<AlbumRef> = {}): AlbumRef => ({
  album: `Record ${coverTrackId}`,
  albumArtist: 'The Examples',
  year: 1999,
  trackCount: 2,
  coverTrackId,
  ...part,
})

export const json = (body: unknown, status = 200): Response =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

type Answer = (url: string, init: RequestInit) => Response | Promise<Response>

/** Answers GET and PUT by the longest matching start of the URL. */
export function mockFetch(routes: Record<string, unknown>) {
  const spy = vi.fn((url: string, init: RequestInit = {}): Promise<Response> => {
    const match = Object.keys(routes)
      .filter((start) => url.startsWith(start))
      .sort((a, b) => b.length - a.length)[0]
    if (match === undefined) {
      return Promise.resolve(json({ error: { code: 'not_found', message: `No ${url}` } }, 404))
    }
    const answer = routes[match]
    return Promise.resolve(
      typeof answer === 'function' ? (answer as Answer)(url, init) : json(answer),
    )
  })
  vi.stubGlobal('fetch', spy)
  return spy
}

/** A promise that the test settles when it likes. */
export function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve: (body: unknown, status = 200) => resolve(json(body, status)) }
}
