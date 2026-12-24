// Shared by the playlist tests.
import type { Track } from '../api/types'
import type { Action, TrackLookup, Working } from './working'
import { apply, emptyWorking } from './working'

export function track(id: number, over: Partial<Track> = {}): Track {
  return {
    id, title: `Song ${id}`, artist: 'Alex', albumArtist: 'Alex', album: `Album ${id}`,
    year: 2000, genre: 'Rock', composer: '', trackNo: 1, discNo: 1, lengthMs: 200000,
    codec: 'mp3', bitrate: 320, missing: false,
    stats: { playCount: 0, skipCount: 0, score: null, rating: null, firstPlayed: null, lastPlayed: null },
    ...over,
  }
}

export function library(tracks: Track[] = []): TrackLookup {
  const byId = new Map(tracks.map((t) => [t.id, t]))
  return (id) => byId.get(id)
}

/** A small seeded generator (mulberry32), so every run is the same. */
export function seeded(seed = 1): () => number {
  let a = seed
  return () => {
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export function player(info: TrackLookup = library(), seed = 1) {
  const random = seeded(seed)
  const run = (w: Working, ...actions: Action[]): Working =>
    actions.reduce((state, action) => apply(state, action, info, random), w)
  const list = (...ids: number[]): Working => run(emptyWorking(), { type: 'append', trackIds: ids })
  return { info, random, run, list }
}

export const key = (w: Working, index: number): string => w.rows[index]!.key
export const trackOf = (w: Working, rowKey: string | null): number | undefined =>
  w.rows.find((r) => r.key === rowKey)?.trackId
export const orderIds = (w: Working): number[] => w.order.map((k) => trackOf(w, k)!)
export const rowIds = (w: Working): number[] => w.rows.map((r) => r.trackId)
