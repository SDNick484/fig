import { signal, type ReadonlySignal } from '@preact/signals'
import type { Track } from '../api/types'
import { noteStats, statsMark } from '../stats/ratings'

/** The most ids GET /api/tracks takes. */
const BATCH = 500
const RETRY_DELAYS_MS = [2000, 5000, 15_000, 30_000]

/**
 * The tracks of the working playlist by id, for the player and for every row. A track the
 * server does not know is there too, with `missing: true` and no title.
 */
export interface TrackCache {
  readonly all: ReadonlySignal<ReadonlyMap<number, Track>>
  /** Undefined until it has been fetched. Reads the signal, so a component follows it. */
  get(id: number): Track | undefined
  /** Fetches those that are not here yet, the first ones first. */
  want(ids: Iterable<number>): void
  /** Fetches these again. */
  refresh(ids: Iterable<number>): void
  /** The file is gone, which the server's list may not know before the next scan. */
  markMissing(id: number): void
  /** The file is there after all. */
  markFound(id: number): void
  /** Statistics are per profile, so nothing is kept when it changes. */
  forget(): void
}

export interface TrackCacheOptions {
  fetch(ids: number[]): Promise<Track[]>
  wait(ms: number): Promise<void>
}

function unknown(id: number): Track {
  return {
    id, title: '', artist: '', albumArtist: '', album: '', year: null, genre: '', composer: '',
    trackNo: null, discNo: null, lengthMs: 0, codec: '', bitrate: null, missing: true,
    stats: { playCount: 0, skipCount: 0, score: null, rating: null, firstPlayed: null, lastPlayed: null },
  }
}

export function createTrackCache(options: TrackCacheOptions): TrackCache {
  const all = signal<ReadonlyMap<number, Track>>(new Map())
  let waiting = new Set<number>()
  let asked = new Set<number>()
  const gone = new Set<number>()
  let running = false
  let generation = 0

  async function run(): Promise<void> {
    if (running) return
    running = true
    const mine = generation
    let failures = 0
    while (waiting.size > 0) {
      const ids = [...waiting].slice(0, BATCH)
      for (const id of ids) waiting.delete(id)
      asked = new Set(ids)
      const mark = statsMark()
      let tracks: Track[] | null = null
      try {
        tracks = await options.fetch(ids)
      } catch {
        // Asked for again below. Until then these tracks count as playable.
      }
      if (mine !== generation) return
      asked = new Set()
      if (tracks) {
        failures = 0
        const next = new Map(all.peek())
        for (const id of ids) next.set(id, unknown(id))
        for (const track of tracks) next.set(track.id, gone.has(track.id) ? { ...track, missing: true } : track)
        noteStats(tracks, mark)
        all.value = next
      } else {
        waiting = new Set([...ids, ...waiting])
        await options.wait(RETRY_DELAYS_MS[Math.min(failures++, RETRY_DELAYS_MS.length - 1)]!)
        if (mine !== generation) return
      }
    }
    running = false
  }

  const refresh = (ids: Iterable<number>) => {
    for (const id of ids) waiting.add(id)
    void run()
  }

  return {
    all,
    get: (id) => all.value.get(id),
    want(ids) {
      const known = all.peek()
      for (const id of ids) if (!known.has(id) && !asked.has(id)) waiting.add(id)
      void run()
    },
    refresh,
    markMissing(id) {
      const track = all.peek().get(id)
      gone.add(id)
      if (!track?.missing) {
        all.value = new Map(all.peek()).set(id, { ...(track ?? unknown(id)), missing: true })
      }
      if (!track) refresh([id])
    },
    markFound(id) {
      if (gone.delete(id) || all.peek().get(id)?.missing) refresh([id])
    },
    forget() {
      gone.clear()
      generation++
      running = false
      waiting = new Set()
      asked = new Set()
      all.value = new Map()
    },
  }
}
