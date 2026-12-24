// What is kept of the player between visits, and the check of what comes back.
import type { LoadedFrom } from './commands'
import type { Row, Working } from '../playlist/working'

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
  if (!isObject(value) || !isObject(value.working)) return null
  const w = value.working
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

  const at = value.positionMs
  return {
    working: {
      rows: w.rows, order: w.order, current: w.current, place: w.place, queue: w.queue,
      stopAfter: w.stopAfter, repeat, shuffle, history: w.history, loadedFrom: w.loadedFrom,
      savedIds: w.savedIds,
    },
    positionMs: typeof at === 'number' && Number.isFinite(at) && at > 0 ? at : 0,
  }
}
