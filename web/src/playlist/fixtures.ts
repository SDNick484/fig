// Shared by the playlist tests.
import { expect } from 'vitest'
import type { Track } from '../api/types'
import { KEEP_RECENT, MOST_SEEDS } from './dynamic'
import type { Action, Pick, Reason, TrackLookup, Working } from './working'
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

/** What the server picked. */
export const picks = (trackIds: number[], why?: Reason[]): Pick[] =>
  trackIds.map((trackId) => (why ? { trackId, why } : { trackId }))

export const key = (w: Working, index: number): string => w.rows[index]!.key
export const trackOf = (w: Working, rowKey: string | null): number | undefined =>
  w.rows.find((r) => r.key === rowKey)?.trackId
export const orderIds = (w: Working): number[] => w.order.map((k) => trackOf(w, k)!)
export const rowIds = (w: Working): number[] => w.rows.map((r) => r.trackId)

export function freeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null && !Object.isFrozen(value)) {
    Object.freeze(value)
    Object.values(value).forEach(freeze)
  }
  return value
}

/** What holds for every state, whatever has been done to it. */
export function check(w: Working): void {
  const keys = w.rows.map((r) => r.key)
  const known = new Set(keys)
  expect(known.size).toBe(keys.length)
  expect([...w.order].sort()).toEqual([...keys].sort())
  if (w.shuffle === 'off') expect(w.order).toEqual(keys)
  for (const key of [...w.queue, ...w.history, w.stopAfter, w.current, w.place]) {
    if (key !== null) expect(known.has(key)).toBe(true)
  }
  expect(new Set(w.queue).size).toBe(w.queue.length)
  if (w.dynamic !== null) {
    expect([w.shuffle, w.loadedFrom, w.savedIds]).toEqual(['off', null, []])
    expect(['off', 'track']).toContain(w.repeat)
    if (w.current !== null) expect(w.place).toBe(w.current)
    expect(w.dynamic.recent.length).toBeLessThanOrEqual(KEEP_RECENT)
    expect(w.dynamic.before?.dynamic ?? null).toBeNull()
    const { playlistId, similar } = w.dynamic
    expect(playlistId === null).toBe(similar !== null)
    if (similar !== null) {
      expect(similar.seeds.length).toBeGreaterThan(0)
      expect(similar.seeds.length).toBeLessThanOrEqual(MOST_SEEDS)
      for (const ids of [similar.seeds, similar.skipped]) expect(new Set(ids).size).toBe(ids.length)
    }
  }
}
