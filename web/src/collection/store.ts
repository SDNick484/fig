// The tree of the Collection pane. It lives here, not in the components, so that
// hiding the pane, or laying the screen out again, loses nothing.
import { signal } from '@preact/signals'
import { api, ApiError } from '../api/client'
import type { Track } from '../api/types'
import { persistedSignal } from '../storage'

export const GROUPS = {
  albumArtist: 'Album artist',
  artist: 'Artist',
  album: 'Album',
  yearAlbum: 'Year and album',
  year: 'Year',
  genre: 'Genre',
  composer: 'Composer',
} as const
export type Group = keyof typeof GROUPS

export interface CollectionNode {
  key: string
  label: string
  divider: string
  trackCount: number
  coverTrackId: number | null
}

export interface Query {
  group: readonly Group[]
  filter: string
}

export type Entry =
  | { state: 'loading'; slow: boolean }
  | { state: 'error'; message: string }
  | { state: 'nodes'; nodes: CollectionNode[] }
  | { state: 'tracks'; tracks: Track[] }

export interface View {
  /** Stays while levels are added to the view. A new query gives a new one. */
  id: number
  query: Query
  root: CollectionNode[]
  /** What has been loaded below a node, by its path as JSON. */
  children: ReadonlyMap<string, Entry>
  /** The nodes the filter opened by itself. Null when the user's own are in force. */
  auto: ReadonlySet<string> | null
  scrollTop: number
}

export type Status = 'scanning' | 'unavailable' | 'empty'

const FILTER_WAIT = 250
const SLOW = 200
const SCAN_POLL = 5000
/** The filter opens the tree by itself up to this many albums. */
const AUTO_ALBUMS = 20
/** Levels below the albums are opened by the filter only while they stay this small. */
const AUTO_BELOW = 50

export const grouping = persistedSignal<readonly Group[]>(
  'fig.collectionGroup',
  ['albumArtist', 'album'],
  (value) =>
    Array.isArray(value) &&
    value.length >= 1 &&
    value.length <= 3 &&
    new Set(value).size === value.length &&
    value.every((name) => typeof name === 'string' && Object.hasOwn(GROUPS, name))
      ? (value as Group[])
      : undefined,
)

/** What is in the filter field. The tree follows it a moment later. */
export const filterText = signal('')
export const view = signal<View | null>(null)
/** The nodes the user opened, by path as JSON. */
export const opened = signal<ReadonlySet<string>>(new Set())
/** A new tree has been on its way for long enough to say so. */
export const loading = signal(false)
export const failure = signal<string | null>(null)
/** Why the whole collection is empty. */
export const status = signal<Status | null>(null)

let latest = 0
let ids = 0
/** The unfiltered tree, kept while a filtered one is shown. */
let unfiltered: View | null = null
/** The query of the tree on its way, or null. */
let pending: Query | null = null
let debounce: ReturnType<typeof setTimeout> | undefined
let slowTimer: ReturnType<typeof setTimeout> | undefined
let pollTimer: ReturnType<typeof setTimeout> | undefined

export function resetCollection(): void {
  latest++
  clearTimeout(debounce)
  clearTimeout(slowTimer)
  clearTimeout(pollTimer)
  unfiltered = null
  pending = null
  filterText.value = ''
  view.value = null
  opened.value = new Set()
  loading.value = false
  failure.value = null
  status.value = null
}

function search(query: Query, path: readonly string[]): string {
  const params = new URLSearchParams({ group: query.group.join(',') })
  if (path.length > 0) params.set('path', JSON.stringify(path))
  if (query.filter) params.set('filter', query.filter)
  return params.toString()
}

async function level(query: Query, path: readonly string[]): Promise<Entry> {
  const answer = await api<{ nodes?: CollectionNode[]; tracks?: Track[] }>(
    `/api/collection?${search(query, path)}`,
  )
  if (answer.tracks) return { state: 'tracks', tracks: answer.tracks }
  return { state: 'nodes', nodes: answer.nodes ?? [] }
}

export async function trackIds(query: Query, path: readonly string[]): Promise<number[]> {
  const answer = await api<{ ids: number[] }>(`/api/collection/track-ids?${search(query, path)}`)
  return answer.ids
}

const message = (error: unknown) => (error instanceof ApiError ? error.message : 'Something went wrong')

async function levelOrError(query: Query, path: readonly string[]): Promise<Entry> {
  try {
    return await level(query, path)
  } catch (error) {
    return { state: 'error', message: message(error) }
  }
}

/** Every level the filter opens by itself, or null when there are too many albums. */
async function openByItself(query: Query, root: CollectionNode[], current: () => boolean) {
  const found = query.group.findIndex((name) => name === 'album' || name === 'yearAlbum')
  // Without an album level, the last level stands in for the albums.
  const albums = found >= 0 ? found : query.group.length - 1
  const children = new Map<string, Entry>()
  const open = new Set<string>()
  let paths = root.map((node) => [node.key])
  for (let depth = 0; depth < query.group.length && current(); depth++) {
    if (depth <= albums && paths.length > AUTO_ALBUMS) return null
    if (depth > albums && paths.length > AUTO_BELOW) break
    const loaded = await Promise.all(paths.map((path) => levelOrError(query, path)))
    const below: string[][] = []
    loaded.forEach((entry, at) => {
      const path = paths[at]!
      open.add(JSON.stringify(path))
      children.set(JSON.stringify(path), entry)
      if (entry.state === 'nodes') below.push(...entry.nodes.map((node) => [...path, node.key]))
    })
    paths = below
  }
  return { open, children }
}

/** The levels of the nodes that are open already, so a new tree appears in one piece. */
async function loadOpened(query: Query, root: CollectionNode[], current: () => boolean) {
  const children = new Map<string, Entry>()
  let paths = root.map((node) => [node.key])
  while (paths.length > 0 && current()) {
    const wanted = paths.filter((path) => opened.value.has(JSON.stringify(path)))
    const loaded = await Promise.all(wanted.map((path) => levelOrError(query, path)))
    paths = []
    loaded.forEach((entry, at) => {
      const path = wanted[at]!
      children.set(JSON.stringify(path), entry)
      if (entry.state === 'nodes') paths.push(...entry.nodes.map((node) => [...path, node.key]))
    })
  }
  return children
}

function settle(): void {
  pending = null
  clearTimeout(slowTimer)
  loading.value = false
}

async function watchStatus(token: number): Promise<void> {
  let next: Status = 'empty'
  try {
    const answer = await api<{ state?: string }>('/api/library/status')
    if (answer.state === 'scanning' || answer.state === 'unavailable') next = answer.state
  } catch {
    // Without a status, an empty collection is just empty.
  }
  if (token !== latest) return
  const wasScanning = status.value === 'scanning'
  status.value = next
  if (next === 'scanning') pollTimer = setTimeout(() => void reload(), SCAN_POLL)
  // The scan ended between the last tree and this answer.
  else if (wasScanning && next === 'empty') void build(queryNow(), false)
}

async function build(query: Query, watch = true): Promise<void> {
  const token = ++latest
  const current = () => token === latest
  pending = query
  failure.value = null
  clearTimeout(slowTimer)
  clearTimeout(pollTimer)
  slowTimer = setTimeout(() => (loading.value = true), SLOW)
  try {
    const top = await level(query, [])
    if (!current()) return
    const root = top.state === 'nodes' ? top.nodes : []
    const auto = query.filter ? await openByItself(query, root, current) : null
    const children = auto ? auto.children : await loadOpened(query, root, current)
    if (!current()) return
    settle()
    const shown = view.value
    if (shown && !shown.query.filter && query.filter) unfiltered = shown
    if (!query.filter) unfiltered = null
    view.value = { id: ++ids, query, root, children, auto: auto?.open ?? null, scrollTop: 0 }
    if (root.length === 0 && !query.filter) {
      if (watch) void watchStatus(token)
    } else status.value = null
  } catch (error) {
    if (!current()) return
    settle()
    failure.value = message(error)
  }
}

const queryNow = (): Query => ({ group: grouping.value, filter: filterText.value.trim() })

const same = (a: Query, b: Query) => a.filter === b.filter && a.group.join() === b.group.join()

/** Show the tree for what is in the filter field and the grouping. */
function apply(): void {
  clearTimeout(debounce)
  const query = queryNow()
  if (pending && same(pending, query)) return
  if (view.value && same(view.value.query, query)) {
    // Typed and taken back: what is on its way is not wanted any more.
    if (pending) {
      latest++
      settle()
    }
    failure.value = null
    return
  }
  if (!query.filter && unfiltered && same(unfiltered.query, query)) {
    latest++
    settle()
    failure.value = null
    view.value = unfiltered
    unfiltered = null
    loadMissing()
    return
  }
  void build(query)
}

export function reload(): Promise<void> {
  return build(queryNow())
}

/** Called when the pane appears. */
export function start(): void {
  if (!view.value && !pending) void reload()
}

export function setFilter(text: string): void {
  filterText.value = text
  clearTimeout(debounce)
  debounce = setTimeout(apply, FILTER_WAIT)
}

export function clearFilter(): void {
  filterText.value = ''
  apply()
}

export function setGrouping(group: readonly Group[]): void {
  if (group.join() === grouping.value.join()) return
  grouping.value = group
  // Keys of one grouping mean nothing in another.
  opened.value = new Set()
  unfiltered = null
  apply()
}

function patch(id: number, key: string, entry: Entry): void {
  const put = (to: View): View => ({ ...to, children: new Map(to.children).set(key, entry) })
  if (view.value?.id === id) view.value = put(view.value)
  else if (unfiltered?.id === id) unfiltered = put(unfiltered)
}

export async function loadNode(path: readonly string[]): Promise<void> {
  const shown = view.value
  if (!shown) return
  const key = JSON.stringify(path)
  const { id, query } = shown
  patch(id, key, { state: 'loading', slow: false })
  const timer = setTimeout(() => patch(id, key, { state: 'loading', slow: true }), SLOW)
  const entry = await levelOrError(query, path)
  clearTimeout(timer)
  patch(id, key, entry)
}

/** Load whatever is open in the tree and not there yet. */
function loadMissing(): void {
  const shown = view.value
  if (!shown) return
  const open = shown.auto ?? opened.value
  const walk = (nodes: CollectionNode[], above: string[]) => {
    for (const node of nodes) {
      const path = [...above, node.key]
      const key = JSON.stringify(path)
      if (!open.has(key)) continue
      const entry = shown.children.get(key)
      if (!entry) void loadNode(path)
      else if (entry.state === 'nodes') walk(entry.nodes, path)
    }
  }
  walk(shown.root, [])
}

export function setOpen(path: readonly string[], open: boolean): void {
  const shown = view.value
  if (!shown) return
  const key = JSON.stringify(path)
  const next = new Set(shown.auto ?? opened.value)
  if (open) next.add(key)
  else next.delete(key)
  if (shown.auto) view.value = { ...shown, auto: next }
  else opened.value = next
  if (!open) return
  const entry = view.value!.children.get(key)
  if (!entry || entry.state === 'error') void loadNode(path)
  else loadMissing()
}
