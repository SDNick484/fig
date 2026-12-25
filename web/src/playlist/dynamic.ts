// The endless list: a smart playlist, or songs similar to those of a playlist, that is topped up
// while it plays.
//
// Its rows are the played ones, the one playing, and the upcoming ones, in this order, and `place`
// is the last row that started. Shuffle is off and repeat is off or track, so the play order is
// the row order. apply() in working.ts keeps all of this true with what is here.
//
// The idea is the dynamic playlist of Strawberry (src/playlist/playlist.cpp).
import type { Row, TrackLookup, Working } from './working'

export const KEEP_PLAYED = 5
export const KEEP_UPCOMING = 15
export const KEEP_RECENT = 1000
/** The most starting songs that the server takes. */
export const MOST_SEEDS = 500
/** How many songs Add similar songs adds. */
export const ADD_SIMILAR = 15

/** What the songs of an endless list are similar to. */
export interface Similar {
  /** The starting songs, each once: those of the playlist, and those added by hand since. */
  seeds: number[]
  /** The songs that the list added and the listener skipped, each once. */
  skipped: number[]
}

export interface Dynamic {
  /** The smart playlist. Null when `similar` is set. */
  playlistId: number | null
  similar: Similar | null
  name: string
  /** The tracks the list has added, each once, by when it was added last. The oldest is first. */
  recent: number[]
  /** The replaced playlist. Its own `dynamic` is null. Null here if it could not be kept. */
  before: Working | null
}

/** Where the row is that started last, or -1. The rows after it are the upcoming ones. */
export function placeAt(w: Working): number {
  return w.place === null ? -1 : w.rows.findIndex((row) => row.key === w.place)
}

/** How many tracks to ask the server for: 0 when the list is not endless. */
export function missingUpcoming(w: Working): number {
  if (w.dynamic === null) return 0
  return Math.max(0, KEEP_UPCOMING - (w.rows.length - 1 - placeAt(w)))
}

/** The track of the current row and those of the upcoming rows: what a top-up must not add. */
export function upcomingIds(w: Working): number[] {
  const from = w.current === null ? placeAt(w) + 1 : placeAt(w)
  return w.rows.slice(from).map((row) => row.trackId)
}

export function addRecent(recent: number[], added: number[]): number[] {
  const again = new Set(added)
  return [...recent.filter((id) => !again.has(id)), ...again].slice(-KEEP_RECENT)
}

/** `count` of the items, evenly spread and in the same order, or all if there are no more. */
function evenly<T>(items: T[], count: number): T[] {
  if (items.length <= count) return items
  return Array.from({ length: count }, (_, i) => items[Math.floor(((i + 0.5) * items.length) / count)]!)
}

export function startingSongs(trackIds: number[]): number[] {
  return evenly([...new Set(trackIds)], MOST_SEEDS)
}

/** Songs added by hand are starting songs too. If there are too many, the earlier ones make room. */
export function joinSeeds(dynamic: Dynamic | null, trackIds: number[]): Dynamic | null {
  if (!dynamic?.similar) return dynamic
  const { seeds } = dynamic.similar
  const there = new Set(seeds)
  const added = startingSongs(trackIds.filter((id) => !there.has(id)))
  if (added.length === 0) return dynamic
  return { ...dynamic, similar: { ...dynamic.similar, seeds: [...evenly(seeds, MOST_SEEDS - added.length), ...added] } }
}

/**
 * A normal playlist as the start of an endless list. Its rows take the order they play in, so
 * that the ones after the current row are the upcoming ones, and the history only goes up the rows.
 */
export function inPlayOrder(w: Working, info: TrackLookup): Pick<Working, 'rows' | 'order' | 'place' | 'history'> {
  const byKey = new Map(w.rows.map((row) => [row.key, row]))
  const ordered = { ...w, rows: w.shuffle === 'off' ? w.rows : w.order.map((key) => byKey.get(key)!) }
  // A queued row that plays is not where the order goes on from. Here it is.
  const rows = w.current === null ? ordered.rows : rowsWhenStarted(ordered, w.current, info)
  const order = rows.map((row) => row.key)
  const place = w.current ?? w.place

  const index = new Map(order.map((key, i) => [key, i]))
  let above = place === null ? 0 : index.get(place)! + (w.current === null ? 1 : 0)
  const history: string[] = []
  for (const key of [...w.history].reverse()) {
    if (index.get(key)! >= above) continue
    above = index.get(key)!
    history.unshift(key)
  }
  return { rows, order, place, history }
}

/** The rows once `key` starts: it follows the row that started before it. */
export function rowsWhenStarted(w: Working, key: string, info: TrackLookup): Row[] {
  const at = placeAt(w)
  const from = w.rows.findIndex((row) => row.key === key)
  // Missing songs that are passed over on the way stay above it. Moved below, they would fill the
  // upcoming rows with songs that never play.
  if (from === at) return w.rows
  if (from > at && w.rows.slice(at + 1, from).every((row) => info(row.trackId)?.missing)) return w.rows
  const rest = w.rows.filter((row) => row.key !== key)
  const to = from < at ? at : at + 1
  return [...rest.slice(0, to), w.rows[from]!, ...rest.slice(to)]
}

/**
 * The played rows that leave, the oldest first. A queued one stays, because it is still to be
 * played, and so do those in `keep`: the one still heard while songs that fail pass, and one
 * chosen by hand that is on its way.
 */
export function tooOld(w: Working, keep: (string | null | undefined)[]): string[] {
  const played = w.rows.slice(0, Math.max(0, placeAt(w))).map((row) => row.key)
  if (played.length <= KEEP_PLAYED) return []
  const staying = new Set([...w.queue, ...keep])
  return played
    .filter((key) => !staying.has(key))
    .slice(0, played.length - KEEP_PLAYED)
}

/**
 * Undo, back to an endless list: `snapshot` with what has started since moved up to follow its
 * played rows, so that nothing is passed over. Usually nothing has.
 */
export function catchUp(snapshot: Working, w: Working): Pick<Working, 'rows' | 'current' | 'place'> {
  const at = placeAt(snapshot)
  const later = new Map(snapshot.rows.slice(at + 1).map((row) => [row.key, row]))
  const earlier = new Set(snapshot.history)
  const since = new Set(w.history.filter((key) => !earlier.has(key) && key !== w.current))
  if (w.current !== null) since.add(w.current)
  const started = [...since].flatMap((key) => later.get(key) ?? [])
  for (const row of started) later.delete(row.key)

  const known = w.current !== null && snapshot.rows.some((row) => row.key === w.current)
  const nothing = w.current === null && started.length === 0
  const current = known ? w.current : nothing ? snapshot.current : null
  return {
    rows: started.length ? [...snapshot.rows.slice(0, at + 1), ...started, ...later.values()] : snapshot.rows,
    current,
    place: current ?? started.at(-1)?.key ?? snapshot.place,
  }
}

/** Undo: what `snapshot` had added, and what was added since, without what leaves unheard. */
export function recentAfterUndo(snapshot: Working, dynamic: Dynamic, w: Working): Dynamic {
  if (w.dynamic?.playlistId !== dynamic.playlistId) return dynamic
  const kept = new Set(snapshot.rows.map((row) => row.key))
  const unheard = new Set(
    w.rows.slice(placeAt(w) + 1).filter((row) => !kept.has(row.key)).map((row) => row.trackId),
  )
  // What was remembered then comes first, in the same order. The rest was added since.
  let at = 0
  const since = w.dynamic.recent.findIndex((id) => {
    const found = dynamic.recent.indexOf(id, at)
    at = found + 1
    return found < 0
  })
  const added = since < 0 ? [] : w.dynamic.recent.slice(since).filter((id) => !unheard.has(id))
  // A skip is no step to undo.
  const similar = dynamic.similar && {
    ...dynamic.similar,
    skipped: addRecent(dynamic.similar.skipped, w.dynamic.similar?.skipped ?? []),
  }
  return { ...dynamic, similar, recent: addRecent(dynamic.recent, added) }
}
