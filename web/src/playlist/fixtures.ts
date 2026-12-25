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

const same = <T>(a: T[], b: T[]): boolean => a.length === b.length && a.every((item, i) => item === b[i])
const once = <T>(items: T[]): boolean => new Set(items).size === items.length

/**
 * What holds for every state, whatever has been done to it. There is one expect for all of it,
 * because this runs thousands of times, and each expect takes a while.
 */
export function check(w: Working): void {
  const keys = w.rows.map((r) => r.key)
  const known = new Set(keys)
  const marks = [...w.queue, ...w.history, w.stopAfter, w.current, w.place]
  const rules: Record<string, boolean> = {
    'each key is there once': once(keys),
    'the order has the keys of the rows': same([...w.order].sort(), [...keys].sort()),
    'without shuffle, the order is that of the rows': w.shuffle !== 'off' || same(w.order, keys),
    'every mark is on a row': marks.every((key) => key === null || known.has(key)),
    'a row is queued once': once(w.queue),
  }
  if (w.dynamic !== null) {
    const { playlistId, similar, recent, before } = w.dynamic
    Object.assign(rules, {
      'an endless list has no shuffle': w.shuffle === 'off',
      'an endless list is not a saved one': w.loadedFrom === null && w.savedIds.length === 0,
      'an endless list repeats a track or nothing': w.repeat === 'off' || w.repeat === 'track',
      'the place is the current row': w.current === null || w.place === w.current,
      'recent songs have a limit': recent.length <= KEEP_RECENT,
      'what was replaced is not endless': (before?.dynamic ?? null) === null,
      'it is a smart playlist or similar songs': (playlistId === null) === (similar !== null),
      'there are starting songs, up to a limit':
        similar === null || (similar.seeds.length > 0 && similar.seeds.length <= MOST_SEEDS),
      'each starting song is there once': similar === null || once(similar.seeds),
      'each skipped song is there once': similar === null || once(similar.skipped),
    })
  }
  expect(Object.keys(rules).filter((rule) => !rules[rule])).toEqual([])
}
