// The tree of the Collection pane. It lives here, not in the components, so that
// hiding the pane, or laying the screen out again, loses nothing.
import { signal } from '@preact/signals'
import { api, ApiError } from '../api/client'
import type { Track } from '../api/types'
import { visiblePane } from '../layout/panes'
import { fetchStatus, type LibraryStatus } from '../settings/library'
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
  /** A scan finished while this tree was out of sight. */
  stale?: boolean
}

export type Status = 'scanning' | 'unavailable' | 'empty'

const FILTER_WAIT = 250
const SLOW = 200
const SCAN_POLL = 5000
/** How often the status is asked about when no scan is being followed. */
const CHECK = 60_000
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
let checkTimer: ReturnType<typeof setTimeout> | undefined

/** Bumped when a scan has changed what the tree shows, for other panes that list music. */
export const libraryChanged = signal(0)

let watching = false
/** The last answer about the library, or null when there was none. */
let library: LibraryStatus | null = null
let askedAt = -Infinity
let asking: Promise<void> | null = null
/** Answers to questions from before a reset are dropped. */
let epoch = 0
/** When the scan finished that the tree has in it. Undefined until the first answer. */
let seen: number | null | undefined

export function resetCollection(): void {
  latest++
  clearTimeout(debounce)
  clearTimeout(slowTimer)
  clearTimeout(checkTimer)
  epoch++
  library = null
  askedAt = -Infinity
  asking = null
  seen = undefined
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
async function loadOpened(
  query: Query,
  root: CollectionNode[],
  current: () => boolean,
  open: ReadonlySet<string> = opened.value,
) {
  const children = new Map<string, Entry>()
  let paths = root.map((node) => [node.key])
  while (paths.length > 0 && current()) {
    const wanted = paths.filter((path) => open.has(JSON.stringify(path)))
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

const emptyTree = () =>
  view.value !== null && !view.value.query.filter && view.value.root.length === 0

const reason = (): Status =>
  library?.state === 'scanning' || library?.state === 'unavailable' ? library.state : 'empty'

/** Loads the tree on screen again, with the same branches open, at the same place. */
async function refresh(): Promise<boolean> {
  const shown = view.value
  if (!shown || pending) return false
  const token = latest
  const current = () => token === latest
  try {
    const top = await level(shown.query, [])
    const root = top.state === 'nodes' ? top.nodes : []
    const open = shown.auto ?? opened.value
    const children = await loadOpened(shown.query, root, current, open)
    const now = view.value
    if (!current() || now?.id !== shown.id) return false
    // Better the old tree than one with holes in it.
    if ([...children.values()].some((entry) => entry.state === 'error')) return false
    // The id stays, so the list on screen stays, with its place and its focus.
    view.value = { ...now, root, children, stale: false }
    if (root.length > 0) status.value = null
    loadMissing()
    return true
  } catch {
    return false // The tree stays as it was, and the next look tries again.
  }
}

async function ask(): Promise<void> {
  const mine = epoch
  askedAt = Date.now()
  const wasScanning = library?.state === 'scanning'
  let answer: LibraryStatus | null = null
  try {
    answer = await fetchStatus()
  } catch {
    // Without a status, the tree stays, and an empty collection is just empty.
  }
  if (mine !== epoch) return
  library = answer
  if (answer) {
    const finished = answer.lastScan?.finishedAt ?? null
    if (seen === undefined) seen = finished
    const ended = finished !== null && finished !== seen
    if (ended && unfiltered) unfiltered = { ...unfiltered, stale: true }
    // While the first music is being found, an empty tree is looked at again.
    if (ended || (wasScanning && emptyTree())) {
      if (await refresh()) {
        if (ended) seen = finished
        if (ended || !emptyTree()) libraryChanged.value++
      }
    }
  }
  if (mine === epoch && emptyTree()) status.value = reason()
}

/** Asks the server about the library, once however many want to know. */
function check(): Promise<void> {
  if (!asking) {
    const mine = epoch
    asking = ask().finally(() => {
      if (mine !== epoch) return
      asking = null
      schedule()
    })
  }
  return asking
}

/** Sets the time of the next look: rarely, and never while the page is hidden. */
function schedule(): void {
  clearTimeout(checkTimer)
  if (!watching || asking || document.visibilityState === 'hidden') return
  const following = library?.state === 'scanning' && visiblePane.peek() === 'collection'
  const wait = askedAt + (following ? SCAN_POLL : CHECK) - Date.now()
  checkTimer = setTimeout(() => void check(), Math.max(0, wait))
}

/** Looks out for scans while the pane is there. Returns how to stop. */
export function watchLibrary(): () => void {
  watching = true
  document.addEventListener('visibilitychange', schedule)
  const unsubscribe = visiblePane.subscribe(() => schedule())
  return () => {
    watching = false
    clearTimeout(checkTimer)
    document.removeEventListener('visibilitychange', schedule)
    unsubscribe()
  }
}

/** Says why the collection is empty. */
async function explain(token: number): Promise<void> {
  if (asking || !(Date.now() - askedAt < SCAN_POLL)) await check()
  if (token === latest) status.value = reason()
}

async function build(query: Query): Promise<void> {
  const token = ++latest
  const current = () => token === latest
  pending = query
  failure.value = null
  clearTimeout(slowTimer)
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
    if (root.length === 0 && !query.filter) void explain(token)
    else status.value = null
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
    if (!view.value.stale) loadMissing()
    else void refresh().then((done) => done || loadMissing())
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
