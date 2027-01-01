// The working playlist: plain data that survives JSON, changed only by apply().
//
// Actions:
//   { type: 'append', trackIds }                add rows at the end
//   { type: 'insertAfterCurrent', trackIds }    add rows that play next
//   { type: 'insert', trackIds, before }        add rows before the row `before`, or at the end if null
//   { type: 'replace', trackIds, loadedFrom }   start over with other tracks; loadedFrom null if not a saved playlist
//   { type: 'remove', keys }                    take rows out
//   { type: 'move', keys, before }              move rows before the row `before`, or to the end if null
//   { type: 'sort', by, descending }            stable sort of the rows themselves
//   { type: 'clear' }                           take every row out and forget loadedFrom
//   { type: 'toggleQueue', keys }               queue each row at the end, or unqueue it
//   { type: 'queueNext', keys }                 put rows at the front of the queue, in this order
//   { type: 'setStopAfter', key }               mark one row, or none with null
//   { type: 'useStopAfter' }                    the marked row has ended: clear the mark if it is the current row
//   { type: 'setRepeat', repeat }               off, track, album, or playlist
//   { type: 'setShuffle', shuffle }             off, tracks, or albums
//   { type: 'setCurrent', key, back?, keep? }   a row starts playing; back: true when it came from previous()
//                                               keep: a row an endless list must not drop, because it plays soon
//   { type: 'markSaved', loadedFrom, trackIds } after Save and Save as, with the track IDs that were saved
//   { type: 'restore', snapshot }               undo: bring back what Undo.undo() returned
//   { type: 'startDynamic', playlistId, name, trackIds }  replace the rows with an endless list, and keep them in `before`
//   { type: 'startSimilar', name, picks }       make the list endless with songs similar to its own: it keeps its rows
//   { type: 'addSimilar', picks }               add rows that fig picked at the end, once
//   { type: 'topUp', picks }                    the endless list adds rows at the end
//   { type: 'refill', picks, keep? }            the endless list has other rows in place of the upcoming ones, but for `keep`
//   { type: 'skip', trackId }                   the listener skipped a song: a list of similar songs notes it if it added it
//   { type: 'stopDynamic' }                     keep the rows as a normal playlist
//   { type: 'goBack' }                          bring back the playlist the endless list replaced
//
// Rows from append, insertAfterCurrent, and insert are added by hand. In a list of similar songs
// they become starting songs. Rows from picks never do.
//
// While the list is endless (see dynamic.ts), sort leaves the played rows and the current one alone,
// move and insert put nothing new above the current row, which itself stays where it is,
// setShuffle and markSaved do nothing, and setRepeat takes only off and track.
import type { Track } from '../api/types'
import type { LoadedFrom } from '../player/commands'
import {
  addRecent, catchUp, inPlayOrder, joinSeeds, placeAt, recentAfterUndo, rowsWhenStarted, startingSongs, tooOld,
  upcomingIds,
} from './dynamic'
import type { Dynamic, Similar } from './dynamic'
import { mergeShuffled, peekNext, playsAfterWrap, shuffledOrder } from './order'

/** Why fig picked a song: `name` is the starting artist, or the genre. */
export type Reason =
  | { kind: 'similarArtist' | 'sameArtist' | 'genre'; name: string }
  | { kind: 'years' | 'playlist' | 'sitting' }
/** A song that fig picked, with at most two reasons, the strongest first. */
export interface Pick { trackId: number; why?: Reason[] }
export interface Row { key: string; trackId: number; why?: Reason[] }
export type { Dynamic, LoadedFrom, Similar }
export type Repeat = 'off' | 'track' | 'album' | 'playlist'
export type Shuffle = 'off' | 'tracks' | 'albums'
export type SortColumn =
  | 'title' | 'artist' | 'album' | 'genre' | 'year' | 'length' | 'rating' | 'score' | 'playCount' | 'lastPlayed'

export interface Working {
  rows: Row[]
  /** The play order: every row key once. It is the row order unless shuffle is on. */
  order: string[]
  current: string | null
  /**
   * The row the order goes on from. Removing it moves it back. A queued row moves it only if it
   * was next in the order too.
   */
  place: string | null
  queue: string[]
  stopAfter: string | null
  repeat: Repeat
  shuffle: Shuffle
  /** Rows played before the current one, the latest last. */
  history: string[]
  loadedFrom: LoadedFrom | null
  savedIds: number[]
  /** Set while the list is endless. */
  dynamic: Dynamic | null
}

export type Action =
  | { type: 'append'; trackIds: number[] }
  | { type: 'insertAfterCurrent'; trackIds: number[] }
  | { type: 'insert'; trackIds: number[]; before: string | null }
  | { type: 'replace'; trackIds: number[]; loadedFrom: LoadedFrom | null }
  | { type: 'remove'; keys: string[] }
  | { type: 'move'; keys: string[]; before: string | null }
  | { type: 'sort'; by: SortColumn; descending: boolean }
  | { type: 'clear' }
  | { type: 'toggleQueue'; keys: string[] }
  | { type: 'queueNext'; keys: string[] }
  | { type: 'setStopAfter'; key: string | null }
  | { type: 'useStopAfter' }
  | { type: 'setRepeat'; repeat: Repeat }
  | { type: 'setShuffle'; shuffle: Shuffle }
  | { type: 'setCurrent'; key: string | null; back?: boolean; keep?: string }
  | { type: 'markSaved'; loadedFrom: LoadedFrom; trackIds: number[] }
  | { type: 'restore'; snapshot: Working }
  | { type: 'startDynamic'; playlistId: number; name: string; trackIds: number[] }
  | { type: 'startSimilar'; name: string; picks: Pick[] }
  | { type: 'addSimilar'; picks: Pick[] }
  | { type: 'topUp'; picks: Pick[] }
  | { type: 'refill'; picks: Pick[]; keep?: string }
  | { type: 'skip'; trackId: number }
  | { type: 'stopDynamic' }
  | { type: 'goBack' }

/** A track not loaded yet gives undefined. It counts as playable. */
export type TrackLookup = (trackId: number) => Track | undefined

const HISTORY_LIMIT = 500
const collator = new Intl.Collator(undefined, { sensitivity: 'base' })

export function emptyWorking(): Working {
  return {
    rows: [], order: [], current: null, place: null, queue: [], stopAfter: null,
    repeat: 'off', shuffle: 'off', history: [], loadedFrom: null, savedIds: [],
    dynamic: null,
  }
}

export function isChanged(w: Working): boolean {
  if (w.loadedFrom === null) return false
  return w.rows.length !== w.savedIds.length || w.rows.some((row, i) => row.trackId !== w.savedIds[i])
}

const asPicks = (trackIds: number[]): Pick[] => trackIds.map((trackId) => ({ trackId }))

/** The picks that are not in `there`, each once. */
function newPicks(picks: Pick[], there: number[]): Pick[] {
  const seen = new Set(there)
  return picks.filter(({ trackId }) => {
    if (seen.has(trackId)) return false
    seen.add(trackId)
    return true
  })
}

function newRows(taken: Row[], picks: Pick[], random: () => number): Row[] {
  const used = new Set(taken.map((row) => row.key))
  let clash = 0
  return picks.map(({ trackId, why }) => {
    let key = Math.floor(random() * 2 ** 52).toString(36)
    while (used.has(key)) key = `${key.split('.')[0]!}.${(clash++).toString(36)}`
    used.add(key)
    return why?.length ? { key, trackId, why } : { key, trackId }
  })
}

const keysOf = (rows: Row[]): string[] => rows.map((row) => row.key)
const idsOf = (songs: Pick[]): number[] => songs.map((song) => song.trackId)

/** Gives the state new rows, with the order they imply when shuffle is off. */
function withRows(w: Working, rows: Row[], shuffledKeys: () => string[]): Working {
  return { ...w, rows, order: w.shuffle === 'off' ? keysOf(rows) : shuffledKeys() }
}

/** `where`: 'next' is after the current row. Otherwise the row to add before, or null for the end. */
function add(
  w: Working,
  picks: Pick[],
  where: 'next' | { before: string | null },
  info: TrackLookup,
  random: () => number,
): Working {
  if (picks.length === 0) return w
  const added = newRows(w.rows, picks, random)
  const anchor = w.current ?? w.place
  const next = where === 'next'
  let at = w.rows.length
  if (next) at = anchor === null ? 0 : w.rows.findIndex((row) => row.key === anchor) + 1
  else if (where.before !== null) {
    const found = w.rows.findIndex((row) => row.key === where.before)
    // Above the current row of an endless list it would count as played.
    if (found >= 0) at = w.dynamic === null ? found : Math.max(found, placeAt(w) + 1)
  }
  const rows = [...w.rows.slice(0, at), ...added, ...w.rows.slice(at)]
  return withRows(w, rows, () => {
    if (!next) return mergeShuffled(w, rows, added, info, random)
    const from = w.place === null ? 0 : w.order.indexOf(w.place) + 1
    return [...w.order.slice(0, from), ...keysOf(added), ...w.order.slice(from)]
  })
}

function addByHand(
  w: Working,
  trackIds: number[],
  where: 'next' | { before: string | null },
  info: TrackLookup,
  random: () => number,
): Working {
  const next = add(w, asPicks(trackIds), where, info, random)
  return next === w ? w : { ...next, dynamic: joinSeeds(w.dynamic, trackIds) }
}

/** Songs that fig picked, once. An endless list does not count them as its own. */
function addSimilar(w: Working, picks: Pick[], info: TrackLookup, random: () => number): Working {
  return add(w, newPicks(picks, idsOf(w.rows)), { before: null }, info, random)
}

/** The modes the listener chose: an endless list only borrows them. */
function ownModes(w: Working): { repeat: Repeat; shuffle: Shuffle } {
  const { repeat, shuffle } = w.dynamic?.before ?? w
  return { repeat, shuffle }
}

function replace(
  w: Working,
  trackIds: number[],
  loadedFrom: LoadedFrom | null,
  info: TrackLookup,
  random: () => number,
): Working {
  const rows = newRows(w.rows, asPicks(trackIds), random)
  const fresh: Working = {
    ...emptyWorking(),
    ...ownModes(w),
    loadedFrom: loadedFrom && { ...loadedFrom },
    savedIds: loadedFrom ? [...trackIds] : [],
  }
  return withRows(fresh, rows, () => shuffledOrder(rows, null, fresh.shuffle, info, random))
}

function remove(w: Working, keys: string[]): Working {
  const gone = new Set(keys)
  const rows = w.rows.filter((row) => !gone.has(row.key))
  if (rows.length === w.rows.length) return w
  const kept = (key: string | null): key is string => key !== null && !gone.has(key)
  // The place moves back to the nearest row before it that stays.
  let at = w.place === null ? -1 : w.order.indexOf(w.place)
  while (at >= 0 && gone.has(w.order[at]!)) at--
  return {
    ...w,
    rows,
    order: w.order.filter(kept),
    queue: w.queue.filter(kept),
    history: w.history.filter(kept),
    stopAfter: kept(w.stopAfter) ? w.stopAfter : null,
    current: kept(w.current) ? w.current : null,
    place: w.order[at] ?? null,
  }
}

function movedRows(rows: Row[], keys: string[], before: string | null): Row[] {
  const moving = new Set(keys)
  // If `before` is itself moving, aim at the first row after it that stays.
  let target = before === null ? -1 : rows.findIndex((row) => row.key === before)
  while (target >= 0 && target < rows.length && moving.has(rows[target]!.key)) target++
  const beforeKey = target >= 0 ? rows[target]?.key : undefined
  const moved = rows.filter((row) => moving.has(row.key))
  const rest = rows.filter((row) => !moving.has(row.key))
  const at = beforeKey === undefined ? rest.length : rest.findIndex((row) => row.key === beforeKey)
  return [...rest.slice(0, at), ...moved, ...rest.slice(at)]
}

function move(w: Working, keys: string[], before: string | null): Working {
  if (w.dynamic !== null) return moveEndless(w, keys, before)
  const rows = movedRows(w.rows, keys, before)
  if (rows.every((row, i) => row === w.rows[i])) return w
  return withRows(w, rows, () => w.order)
}

/**
 * The row that started last divides the played rows from the upcoming ones, so it stays. An
 * upcoming row goes no higher than right after it, or it would count as played, unheard. A played
 * row that is moved below it is upcoming again.
 */
function moveEndless(w: Working, keys: string[], before: string | null): Working {
  const at = placeAt(w)
  const moving = new Set(keys)
  const movingIn = (rows: Row[]) => keysOf(rows).filter((key) => moving.has(key))
  const played = movingIn(w.rows.slice(0, Math.max(0, at)))
  const upcoming = movingIn(w.rows.slice(at + 1))
  const target = before === null ? -1 : w.rows.findIndex((row) => row.key === before)
  const above = target >= 0 && target <= at
  const rows = above
    ? movedRows(movedRows(w.rows, upcoming, w.rows[at + 1]?.key ?? null), played, before)
    : movedRows(w.rows, [...played, ...upcoming], before)
  if (rows.every((row, i) => row === w.rows[i])) return w
  const again = new Set(above ? [] : played)
  return { ...w, rows, order: keysOf(rows), history: w.history.filter((key) => !again.has(key)) }
}

function sortValue(track: Track | undefined, by: SortColumn): string | number | null {
  if (track === undefined) return null
  switch (by) {
    case 'title':
    case 'artist':
    case 'album':
    case 'genre':
      return track[by] === '' ? null : track[by]
    case 'year':
      return track.year
    case 'length':
      return track.lengthMs
    case 'rating':
    case 'score':
    case 'playCount':
    case 'lastPlayed':
      return track.stats[by]
  }
}

function sort(w: Working, by: SortColumn, descending: boolean, info: TrackLookup): Working {
  const sign = descending ? -1 : 1
  const from = w.dynamic === null ? 0 : placeAt(w) + 1
  const valued = w.rows.slice(from).map((row) => ({ row, value: sortValue(info(row.trackId), by) }))
  valued.sort((a, b) => {
    // Rows without a value stay at the end in both directions.
    if (a.value === null || b.value === null) return Number(a.value === null) - Number(b.value === null)
    if (typeof a.value === 'string') return sign * collator.compare(a.value, b.value as string)
    return sign * (a.value - (b.value as number))
  })
  if (valued.every((entry, i) => entry.row === w.rows[from + i])) return w
  return withRows(w, [...w.rows.slice(0, from), ...valued.map((entry) => entry.row)], () => w.order)
}

function toggleQueue(w: Working, keys: string[]): Working {
  const known = new Set(keysOf(w.rows))
  const queue = new Set(w.queue)
  let changed = false
  for (const key of keys) {
    if (!known.has(key)) continue
    changed = true
    if (!queue.delete(key)) queue.add(key)
  }
  return changed ? { ...w, queue: [...queue] } : w
}

function queueNext(w: Working, keys: string[]): Working {
  const known = new Set(keysOf(w.rows))
  const queue = [...new Set([...keys.filter((key) => known.has(key)), ...w.queue])]
  const same = queue.length === w.queue.length && queue.every((key, i) => key === w.queue[i])
  return same ? w : { ...w, queue }
}

const remember = (history: string[], key: string): string[] => [...history, key].slice(-HISTORY_LIMIT)

function setCurrent(
  w: Working,
  key: string | null,
  back: boolean,
  keep: string | undefined,
  info: TrackLookup,
  random: () => number,
): Working {
  if (key === null) {
    if (w.current === null) return w
    return { ...w, current: null, history: remember(w.history, w.current) }
  }
  if (!w.rows.some((row) => row.key === key)) return w
  if (back) {
    const at = w.history.lastIndexOf(key)
    return { ...w, current: key, place: key, history: at < 0 ? w.history : w.history.slice(0, at) }
  }
  const history = w.current === null || w.current === key ? w.history : remember(w.history, w.current)
  const next: Working = { ...w, current: key, history }
  if (w.dynamic !== null) {
    next.queue = w.queue.filter((queued) => queued !== key)
    // Its row moves, so an earlier turn in the history would lead back to the wrong place.
    next.history = history.filter((played) => played !== key)
    next.rows = rowsWhenStarted(w, key, info)
    next.order = keysOf(next.rows)
    next.place = key
    return remove(next, tooOld(next, [w.current, keep]))
  }
  if (w.queue.includes(key)) {
    next.queue = w.queue.filter((queued) => queued !== key)
    // If the order would have played it now anyway, it goes on from here, or the row plays twice.
    if (peekNext({ ...w, queue: [] }, info, 'button') !== key) return next
  }
  if (playsAfterWrap(w, key, info)) next.order = shuffledOrder(w.rows, key, w.shuffle, info, random)
  next.place = key
  return next
}

/**
 * Rows come back from the snapshot. What is playing, the modes, and marks used since stay.
 * The modes come from the snapshot too if the step started or ended an endless list.
 */
function restore(w: Working, snapshot: Working, info: TrackLookup, random: () => number): Working {
  if (w.dynamic === null && snapshot.dynamic?.before?.rows === w.rows) {
    return returnToEndless(w, snapshot, snapshot.dynamic.before, info, random)
  }
  const known = new Set(keysOf(snapshot.rows))
  const present = new Set(keysOf(w.rows))
  const returning = (key: string) => !present.has(key)
  const has = (key: string | null): key is string => key !== null && known.has(key)

  // With nothing marked, the snapshot's current row is the one that was playing when it was taken.
  const current = w.current === null ? snapshot.current : has(w.current) ? w.current : null
  // A removal may have moved the place back. Unless the order has gone on since, undo that too.
  const movedBack = snapshot.place !== null && returning(snapshot.place) && w.place !== w.current
  // The start of a list of similar songs keeps the rows, but may move the place and shorten the history.
  const started = w.dynamic !== null && snapshot.dynamic === null
  const unmoved = movedBack || (started && w.current === snapshot.current)
  const place = has(w.place) && !unmoved ? w.place : snapshot.place
  const stillQueued = new Set(w.queue)
  const queue = snapshot.queue.filter((key) => returning(key) || stillQueued.has(key))
  const queued = new Set(queue)
  queue.push(...w.queue.filter((key) => has(key) && !queued.has(key)))
  let stopAfter = has(w.stopAfter) ? w.stopAfter : null
  if (stopAfter === null && snapshot.stopAfter !== null && returning(snapshot.stopAfter)) {
    stopAfter = snapshot.stopAfter
  }
  const earlier = started ? snapshot.history : []
  const history = [...earlier, ...w.history.filter((key) => has(key) && !earlier.includes(key))]
  const modes = (w.dynamic === null) === (snapshot.dynamic === null) ? w : snapshot
  // A save made since the snapshot stays.
  const saved = w.loadedFrom !== null && w.loadedFrom.playlistId === snapshot.loadedFrom?.playlistId ? w : snapshot

  const restored: Working = {
    rows: snapshot.rows,
    order: snapshot.order,
    current,
    place,
    ...(snapshot.dynamic && catchUp(snapshot, w)),
    queue,
    stopAfter,
    repeat: modes.repeat,
    shuffle: modes.shuffle,
    history: history.length ? history : snapshot.history,
    loadedFrom: saved.loadedFrom,
    savedIds: saved.savedIds,
    dynamic: snapshot.dynamic && recentAfterUndo(snapshot, snapshot.dynamic, w),
  }
  return withRows(restored, restored.rows, () =>
    snapshot.shuffle === restored.shuffle
      ? snapshot.order
      : shuffledOrder(snapshot.rows, current, restored.shuffle, info, random),
  )
}

/**
 * Undo of Go back. The endless list returns with its own marks and modes: those of `w` belong to
 * the playlist `earlier`, which may have rows in common with it. What has started since starts in
 * the endless list too.
 */
function returnToEndless(
  w: Working,
  snapshot: Working,
  earlier: Working,
  info: TrackLookup,
  random: () => number,
): Working {
  const known = new Set(keysOf(snapshot.rows))
  const before = new Set([...earlier.history, earlier.current])
  const started = [...w.history.filter((key) => !before.has(key)), ...(w.current === null ? [] : [w.current])]
    .filter((key) => known.has(key))
  if (started.length === 0) return { ...snapshot, current: w.current === null ? snapshot.current : null }
  const start = (state: Working, key: string | null) => setCurrent(state, key, false, undefined, info, random)
  const next = started.reduce(start, snapshot)
  return next.current === w.current ? next : start(next, null)
}

function startDynamic(
  w: Working,
  { playlistId, name, trackIds }: Extract<Action, { type: 'startDynamic' }>,
  random: () => number,
): Working {
  if (trackIds.length === 0) return w
  const rows = newRows(w.rows, asPicks(trackIds), random)
  return {
    ...emptyWorking(),
    rows,
    order: keysOf(rows),
    repeat: w.repeat === 'track' ? 'track' : 'off',
    dynamic: {
      playlistId, similar: null, name, recent: addRecent([], trackIds), before: w.dynamic ? w.dynamic.before : w,
    },
  }
}

/** The rows, what plays, and the marks stay, and the picks come after them. */
function startSimilar(
  w: Working,
  { name, picks }: Extract<Action, { type: 'startSimilar' }>,
  info: TrackLookup,
  random: () => number,
): Working {
  const ids = idsOf(w.rows)
  const songs = newPicks(picks, ids)
  if (ids.length === 0 || songs.length === 0) return w
  const from: Working = w.dynamic === null ? { ...w, ...inPlayOrder(w, info) } : w
  const rows = [...from.rows, ...newRows(from.rows, songs, random)]
  return {
    ...from,
    rows,
    order: keysOf(rows),
    repeat: w.repeat === 'track' ? 'track' : 'off',
    shuffle: 'off',
    loadedFrom: null,
    savedIds: [],
    dynamic: {
      playlistId: null,
      similar: { seeds: startingSongs(ids), skipped: [] },
      name,
      recent: addRecent([], idsOf(songs)),
      before: w.dynamic ? w.dynamic.before : w,
    },
  }
}

/** What the server picked goes to the end, but for what plays or is upcoming by now. */
function topUp(w: Working, picks: Pick[], random: () => number): Working {
  if (w.dynamic === null) return w
  const songs = newPicks(picks, upcomingIds(w))
  if (songs.length === 0) return w
  const rows = [...w.rows, ...newRows(w.rows, songs, random)]
  return {
    ...w,
    rows,
    order: keysOf(rows),
    dynamic: { ...w.dynamic, recent: addRecent(w.dynamic.recent, idsOf(songs)) },
  }
}

/** Without a pick to put in their place, the upcoming rows stay. */
function refill(w: Working, picks: Pick[], keep: string | undefined, random: () => number): Working {
  if (w.dynamic === null) return w
  const upcoming = keysOf(w.rows.slice(placeAt(w) + 1)).filter((key) => key !== keep)
  const without = remove(w, upcoming)
  const filled = topUp(without, picks, random)
  return filled === without ? w : filled
}

/** Only for a song that the list has added by itself, and that nobody added by hand as well. */
function skip(w: Working, trackId: number): Working {
  const similar = w.dynamic?.similar
  if (!similar || !w.dynamic!.recent.includes(trackId) || similar.seeds.includes(trackId)) return w
  if (similar.skipped.at(-1) === trackId) return w
  return { ...w, dynamic: { ...w.dynamic!, similar: { ...similar, skipped: addRecent(similar.skipped, [trackId]) } } }
}

function stopDynamic(w: Working, info: TrackLookup, random: () => number): Working {
  if (w.dynamic === null) return w
  const next: Working = { ...w, ...ownModes(w), dynamic: null }
  // Only what is upcoming is shuffled: the others have just been heard.
  const at = Math.max(0, placeAt(w))
  return withRows(next, w.rows, () => [
    ...keysOf(w.rows.slice(0, at)),
    ...shuffledOrder(w.rows.slice(at), w.place, next.shuffle, info, random),
  ])
}


/** Returns a new state, or `w` itself when the action changes nothing. Never changes `w`. */
export function apply(w: Working, a: Action, info: TrackLookup, random: () => number): Working {
  switch (a.type) {
    case 'append':
      return addByHand(w, a.trackIds, { before: null }, info, random)
    case 'insertAfterCurrent':
      return addByHand(w, a.trackIds, 'next', info, random)
    case 'insert':
      return addByHand(w, a.trackIds, { before: a.before }, info, random)
    case 'replace':
      return replace(w, a.trackIds, a.loadedFrom, info, random)
    case 'remove':
      return remove(w, a.keys)
    case 'move':
      return move(w, a.keys, a.before)
    case 'sort':
      return sort(w, a.by, a.descending, info)
    case 'clear':
      return w.rows.length === 0 && w.loadedFrom === null && w.dynamic === null
        ? w
        : { ...emptyWorking(), ...ownModes(w) }
    case 'toggleQueue':
      return toggleQueue(w, a.keys)
    case 'queueNext':
      return queueNext(w, a.keys)
    case 'setStopAfter':
      if (a.key === w.stopAfter || (a.key !== null && !w.rows.some((row) => row.key === a.key))) return w
      return { ...w, stopAfter: a.key }
    case 'useStopAfter':
      return w.stopAfter !== null && w.stopAfter === w.current ? { ...w, stopAfter: null } : w
    case 'setRepeat':
      if (a.repeat === w.repeat) return w
      if (w.dynamic !== null && a.repeat !== 'off' && a.repeat !== 'track') return w
      return { ...w, repeat: a.repeat }
    case 'setShuffle': {
      if (a.shuffle === w.shuffle || w.dynamic !== null) return w
      if (a.shuffle === 'off') return { ...w, shuffle: a.shuffle, order: keysOf(w.rows) }
      const order = shuffledOrder(w.rows, w.current, a.shuffle, info, random)
      return { ...w, shuffle: a.shuffle, order, place: w.current }
    }
    case 'setCurrent':
      return setCurrent(w, a.key, a.back ?? false, a.keep, info, random)
    case 'markSaved':
      // Save as makes another playlist of the songs, and the endless list goes on.
      if (w.dynamic !== null) return w
      return { ...w, loadedFrom: { ...a.loadedFrom }, savedIds: [...a.trackIds] }
    case 'restore':
      return restore(w, a.snapshot, info, random)
    case 'startDynamic':
      return startDynamic(w, a, random)
    case 'startSimilar':
      return startSimilar(w, a, info, random)
    case 'addSimilar':
      return addSimilar(w, a.picks, info, random)
    case 'topUp':
      return topUp(w, a.picks, random)
    case 'refill':
      return refill(w, a.picks, a.keep, random)
    case 'skip':
      return skip(w, a.trackId)
    case 'stopDynamic':
      return stopDynamic(w, info, random)
    case 'goBack':
      return w.dynamic?.before ?? w
  }
}
