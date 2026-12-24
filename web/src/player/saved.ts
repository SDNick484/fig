// What is kept of the player between visits, and the check of what comes back.
import type { LoadedFrom } from './commands'
import { KEEP_RECENT } from '../playlist/dynamic'
import type { Dynamic, Row, Working } from '../playlist/working'

export interface Saved {
  working: Working
  /** Where the current row was. */
  positionMs: number
}

const REPEAT = ['off', 'track', 'album', 'playlist'] as const
const SHUFFLE = ['off', 'tracks', 'albums'] as const

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null
const isId = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) > 0
const isRow = (value: unknown): value is Row =>
  isObject(value) && typeof value.key === 'string' && isId(value.trackId)
const isLoadedFrom = (value: unknown): value is LoadedFrom =>
  isObject(value) &&
  isId(value.playlistId) &&
  typeof value.name === 'string' &&
  Number.isSafeInteger(value.revision)

/** Null for anything the playlist functions could stumble over. */
export function parseSaved(value: unknown): Saved | null {
  if (!isObject(value)) return null
  const working = parseWorking(value.working)
  if (working === null) return null
  const at = value.positionMs
  return {
    working,
    positionMs: typeof at === 'number' && Number.isFinite(at) && at > 0 ? at : 0,
  }
}

function parseWorking(w: unknown): Working | null {
  if (!isObject(w)) return null
  if (!Array.isArray(w.rows) || !w.rows.every(isRow)) return null
  const keys = new Set(w.rows.map((row) => row.key))
  if (keys.size !== w.rows.length) return null

  const isKey = (key: unknown): key is string => typeof key === 'string' && keys.has(key)
  const isKeyOrNull = (key: unknown): key is string | null => key === null || isKey(key)
  const isKeys = (list: unknown): list is string[] => Array.isArray(list) && list.every(isKey)
  const repeat = REPEAT.find((mode) => mode === w.repeat)
  const shuffle = SHUFFLE.find((mode) => mode === w.shuffle)
  if (!isKeys(w.order) || w.order.length !== keys.size || new Set(w.order).size !== keys.size) return null
  if (!isKeys(w.queue) || new Set(w.queue).size !== w.queue.length || !isKeys(w.history)) return null
  if (!isKeyOrNull(w.current) || !isKeyOrNull(w.place) || !isKeyOrNull(w.stopAfter)) return null
  if (!repeat || !shuffle) return null
  if (w.loadedFrom !== null && !isLoadedFrom(w.loadedFrom)) return null
  if (!Array.isArray(w.savedIds) || !w.savedIds.every(isId)) return null

  const working: Working = {
    rows: w.rows, order: w.order, current: w.current, place: w.place, queue: w.queue,
    stopAfter: w.stopAfter, repeat, shuffle, history: w.history, loadedFrom: w.loadedFrom,
    savedIds: w.savedIds, dynamic: null,
  }
  return { ...working, dynamic: parseDynamic(w.dynamic, working) }
}

/** Null if anything is wrong with it, or if `w` is not a list that can be endless. */
function parseDynamic(value: unknown, w: Working): Dynamic | null {
  if (!isObject(value)) return null
  const { playlistId, name, recent } = value
  if (!isId(playlistId) || typeof name !== 'string') return null
  if (!Array.isArray(recent) || !recent.every(isId)) return null
  if (w.shuffle !== 'off' || (w.repeat !== 'off' && w.repeat !== 'track')) return null
  if (w.order.some((key, i) => key !== w.rows[i]!.key)) return null
  // What was replaced was never endless itself, so whatever it says about that is dropped.
  const replaced = value.before
  const before = replaced === null ? null : parseWorking(isObject(replaced) ? { ...replaced, dynamic: null } : null)
  if (replaced !== null && before === null) return null
  return { playlistId, name, recent: recent.slice(-KEEP_RECENT), before }
}
