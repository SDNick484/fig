import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi, type Mock } from 'vitest'
import type { Track } from '../api/types'
import { showPane, visiblePane, coversOpen } from '../layout/panes'
import { commands, type PlayerCommands } from '../player/commands'
import { sidebarTabs } from '../sidebar/registry'
import { dismissToast, Toaster } from '../ui/Toast'
import { DRAG_TYPE } from './actions'
import { CollectionPane } from './CollectionPane'
import { grouping, libraryChanged, resetCollection, type CollectionNode } from './store'
import { coversChanged, coverVersion } from '../covers/coverVersion'

const node = (key: string, label: string, more: Partial<CollectionNode> = {}): CollectionNode => ({
  key,
  label,
  divider: label[0]!,
  trackCount: 2,
  coverTrackId: null,
  ...more,
})

const track = (id: number, title: string): Track => ({
  id,
  title,
  artist: 'Alex Rivers',
  albumArtist: 'Alex Rivers',
  album: 'Low Tide',
  year: 2001,
  genre: 'Folk',
  composer: '',
  trackNo: id,
  discNo: 1,
  lengthMs: 1000,
  codec: 'flac',
  bitrate: null,
  missing: false,
  stats: {
    playCount: 0,
    skipCount: 0,
    score: null,
    rating: null,
    firstPlayed: null,
    lastPlayed: null,
  },
})

type Answer = object | number | Promise<object>
type Server = (path: string[], params: URLSearchParams) => Answer

const library: Server = (path) => {
  if (path.length === 0) {
    return { nodes: [node('k-alex', 'Alex Rivers'), node('k-jordan', 'Jordan Vale')] }
  }
  if (path.length === 1) {
    return {
      nodes: [node(`${path[0]}-low`, `Low Tide ${path[0]}`, { coverTrackId: 7, divider: 'L' })],
    }
  }
  return { tracks: [track(1, 'Harbor'), track(2, 'Gulls')] }
}

let server: Server
let libraryStatus: Answer
let idsAnswer: (path: string[]) => Answer
let requests: URL[]
type Used = Exclude<keyof PlayerCommands, 'unlock' | 'playEndlessly' | 'goBack'>
let player: Record<Used, Mock<(...args: unknown[]) => void>>

beforeEach(() => {
  server = library
  libraryStatus = { state: 'idle', trackCount: 4, more: true }
  idsAnswer = () => ({ ids: [1, 2] })
  requests = []
  resetCollection()
  grouping.value = ['albumArtist', 'album']
  visiblePane.value = 'collection'
  dismissToast()
  player = {
    append: vi.fn(),
    playNext: vi.fn(),
    queue: vi.fn(),
    playNow: vi.fn(),
    replace: vi.fn(),
    seek: vi.fn(),
    togglePlay: vi.fn(),
    undo: vi.fn(),
  }
  commands.current = player
  vi.stubGlobal('fetch', async (input: string) => {
    const url = new URL(input, 'http://example.com')
    requests.push(url)
    const path = JSON.parse(url.searchParams.get('path') ?? '[]') as string[]
    let answer: Answer
    if (url.pathname === '/api/library/status') answer = libraryStatus
    else if (url.pathname === '/api/collection/track-ids') answer = idsAnswer(path)
    else answer = server(path, url.searchParams)
    if (typeof answer === 'number') {
      const error = { error: { code: 'broken', message: 'It broke.' } }
      return new Response(JSON.stringify(error), {
        status: answer,
        headers: { 'Content-Type': 'application/json' },
      })
    }
    return new Response(JSON.stringify(await answer), {
      headers: { 'Content-Type': 'application/json' },
    })
  })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

// Lets fake time pass, and the screen follow.
const tick = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })

function show() {
  return render(
    <>
      <CollectionPane />
      <Toaster />
    </>,
  )
}

const asked = (pathname = '/api/collection') =>
  requests.filter((url) => url.pathname === pathname).map((url) => url.searchParams)
const open = (label: string) => screen.getByRole('button', { name: new RegExp(`^${label}( |$)`) })
const find = (label: string) => screen.findByRole('button', { name: new RegExp(`^${label}( |$)`) })
const rowOf = (text: string) => screen.getByText(text).closest<HTMLElement>('[role="listitem"]')!
const filter = () => screen.getByRole('textbox', { name: 'Filter collection' })
const type = (text: string) => fireEvent.input(filter(), { target: { value: text } })
const toast = () => screen.getAllByRole('status').map((one) => one.textContent).join('')

test('is the second sidebar tab', () => {
  expect(sidebarTabs()).toContainEqual(
    expect.objectContaining({ id: 'collection', label: 'Collection', order: 20 }),
  )
})

test('loads a level when it is opened, with keys sent back as they came', async () => {
  const user = userEvent.setup()
  show()
  await user.click(await find('Alex Rivers'))
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'true')
  await user.click(await find('Low Tide k-alex'))
  expect(await screen.findByText('Gulls')).toBeInTheDocument()
  expect(asked().map((params) => [params.get('group'), params.get('path')])).toEqual([
    ['albumArtist,album', null],
    ['albumArtist,album', '["k-alex"]'],
    ['albumArtist,album', '["k-alex","k-alex-low"]'],
  ])
  expect(asked()[0]!.has('filter')).toBe(false)
  await user.click(open('Alex Rivers'))
  expect(screen.queryByText('Gulls')).not.toBeInTheDocument()
  expect(asked()).toHaveLength(3)
})

test('album rows have a lazy cover with a placeholder when there is none', async () => {
  const user = userEvent.setup()
  const { container } = show()
  await user.click(await find('Alex Rivers'))
  await find('Low Tide')
  const images = container.querySelectorAll('img')
  expect(images).toHaveLength(1)
  expect(images[0]).toHaveAttribute('src', '/api/covers/7?size=64')
  expect(images[0]).toHaveAttribute('loading', 'lazy')
  fireEvent.error(images[0]!)
  expect(container.querySelector('img')).toBeNull()
  expect(container.querySelector('span.fig-collection-cover')).not.toBeNull()
})

test('an album node offers Change cover, and a new choice asks for its picture again', async () => {
  const user = userEvent.setup()
  const { container } = show()
  await user.click(await find('Alex Rivers'))
  await find('Low Tide')
  await user.click(screen.getByRole('button', { name: 'More for Alex Rivers' }))
  expect(screen.queryByRole('menuitem', { name: 'Change cover' })).toBeNull()
  await user.keyboard('{Escape}')
  await user.click(screen.getByRole('button', { name: /^More for Low Tide/ }))
  await user.click(screen.getByRole('menuitem', { name: 'Change cover' }))
  expect(coversOpen.value).toEqual({ trackId: 7 })
  coversOpen.value = null

  // A version of its own: the URLs that failed before are remembered.
  await act(() => coversChanged())
  fireEvent.error(container.querySelector('img')!)
  expect(container.querySelector('img')).toBeNull()
  await act(() => coversChanged())
  expect(container.querySelector('img')).toHaveAttribute(
    'src',
    `/api/covers/7?size=64&v=${coverVersion.value}`,
  )
  coverVersion.value = 0
})

test('offers four presets and three custom levels, and keeps the choice', async () => {
  const user = userEvent.setup()
  show()
  await find('Alex Rivers')
  const group = () => screen.getByRole('button', { name: 'Group by' })
  expect(group()).toHaveTextContent('Group by Album artist / Album')
  await user.click(group())
  expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
    'Artist / Album',
    'Album artist / Album',
    'Genre / Artist / Album',
    'Year / Album',
    'Custom…',
  ])
  await user.click(screen.getByRole('menuitem', { name: 'Genre / Artist / Album' }))
  await waitFor(() => expect(asked().at(-1)!.get('group')).toBe('genre,artist,album'))
  expect(localStorage.getItem('fig.collectionGroup')).toBe('["genre","artist","album"]')

  await user.click(group())
  await user.click(screen.getByRole('menuitem', { name: 'Custom…' }))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Level 2' }), 'None')
  expect(grouping.value).toEqual(['genre', 'album'])
  await user.selectOptions(screen.getByRole('combobox', { name: 'Level 1' }), 'Year and album')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Level 3' }), 'Composer')
  expect(grouping.value).toEqual(['yearAlbum', 'album', 'composer'])
  await user.selectOptions(screen.getByRole('combobox', { name: 'Level 2' }), 'Composer')
  expect(grouping.value).toEqual(['yearAlbum', 'composer'])
  await waitFor(() => expect(asked().at(-1)!.get('group')).toBe('yearAlbum,composer'))
})

test('the filter waits 250 ms and ignores late answers', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let slow!: (value: object) => void
  server = (path, params) => {
    const text = params.get('filter')
    if (text === 'sl') return new Promise((resolve) => (slow = resolve))
    if (text === 'slow' && path.length === 0) return { nodes: [node('n', 'New answer')] }
    return library(path, params)
  }
  show()
  await find('Alex Rivers')
  type('s')
  await tick(100)
  type('sl')
  await tick(200)
  expect(asked()).toHaveLength(1)
  await tick(60)
  expect(asked().at(-1)!.get('filter')).toBe('sl')
  type('slow')
  await tick(260)
  await find('New answer')
  await act(async () => {
    slow({ nodes: [node('o', 'Old answer')] })
    await vi.advanceTimersByTimeAsync(10)
  })
  expect(screen.queryByText('Old answer')).not.toBeInTheDocument()
  expect(screen.getByText('New answer')).toBeInTheDocument()
})

test('the filter opens a small result, and clearing it restores what was open', async () => {
  const user = userEvent.setup()
  show()
  await user.click(await find('Jordan Vale'))
  await find('Low Tide k-jordan')
  type('gull')
  expect(await screen.findAllByText('Gulls')).toHaveLength(2)
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'true')
  expect(asked().at(-1)!.get('filter')).toBe('gull')
  const before = requests.length
  await user.click(screen.getByRole('button', { name: 'Clear filter' }))
  expect(filter()).toHaveValue('')
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'false')
  expect(open('Jordan Vale')).toHaveAttribute('aria-expanded', 'true')
  expect(open('Low Tide k-jordan')).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByText('Gulls')).not.toBeInTheDocument()
  expect(requests).toHaveLength(before)
})

test.each([
  [20, 'true'],
  [21, 'false'],
])('with %i albums the filter leaves the artist open: %s', async (albums, expanded) => {
  server = (path) => {
    if (path.length === 0) return { nodes: [node('a', 'Alex Rivers')] }
    if (path.length === 1) {
      return { nodes: Array.from({ length: albums }, (_, i) => node(`b${i}`, `Album ${i}`)) }
    }
    return { tracks: [] }
  }
  show()
  await find('Alex Rivers')
  type('x')
  await waitFor(() => expect(asked().some((params) => params.has('path'))).toBe(true))
  await waitFor(() => expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', expanded))
  if (albums > 20) expect(screen.queryByText('Album 0')).not.toBeInTheDocument()
})

test('plus and the menu act on a node or a track, and a toast counts the tracks', async () => {
  const user = userEvent.setup()
  show()
  await find('Alex Rivers')
  await user.click(screen.getByRole('button', { name: 'Append Alex Rivers' }))
  await waitFor(() => expect(player.append).toHaveBeenCalledWith([1, 2]))
  expect(toast()).toContain('Appended 2 tracks')
  expect(asked('/api/collection/track-ids')[0]!.get('path')).toBe('["k-alex"]')
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'false')

  for (const [name, command] of [
    ['Append', 'append'],
    ['Play next', 'playNext'],
    ['Queue', 'queue'],
    ['Play now', 'playNow'],
    ['Replace playlist', 'replace'],
  ] as const) {
    player[command].mockClear()
    await user.click(screen.getByRole('button', { name: 'More for Jordan Vale' }))
    await user.click(screen.getByRole('menuitem', { name }))
    await waitFor(() => expect(player[command]).toHaveBeenCalledWith([1, 2]))
    if (command === 'playNext') expect(toast()).toContain('Playing next: 2 tracks')
  }

  await user.click(open('Alex Rivers'))
  await user.click(await find('Low Tide'))
  await screen.findByText('Gulls')
  await user.click(screen.getByRole('button', { name: 'Append Gulls' }))
  await waitFor(() => expect(player.append).toHaveBeenLastCalledWith([2]))
  expect(toast()).toContain('Appended 1 track')
})

test('appends keep the order of the taps, whichever answer comes first', async () => {
  const user = userEvent.setup()
  let first!: (value: object) => void
  idsAnswer = (path) =>
    path[0] === 'k-alex' ? new Promise((resolve) => (first = resolve)) : { ids: [9] }
  show()
  await find('Alex Rivers')
  await user.click(screen.getByRole('button', { name: 'Append Alex Rivers' }))
  await user.click(screen.getByRole('button', { name: 'Append Jordan Vale' }))
  expect(player.append).not.toHaveBeenCalled()
  first({ ids: [3] })
  await waitFor(() => expect(player.append).toHaveBeenCalledTimes(2))
  expect(player.append.mock.calls).toEqual([[[3]], [[9]]])
})

test('a double-click appends and leaves the node as it was', async () => {
  const user = userEvent.setup()
  show()
  await user.dblClick(await find('Alex Rivers'))
  await waitFor(() => expect(player.append).toHaveBeenCalledTimes(1))
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'false')
})

test('a double tap opens a node and appends nothing', async () => {
  const user = userEvent.setup()
  show()
  const alex = await find('Alex Rivers')
  await user.pointer([
    { keys: '[TouchA]', target: alex },
    { keys: '[TouchA]', target: alex },
  ])
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'true')
  expect(player.append).not.toHaveBeenCalled()
  expect(asked('/api/collection/track-ids')).toHaveLength(0)
})

test('a click on a track only focuses it, and a double-click appends it', async () => {
  const user = userEvent.setup()
  show()
  await user.click(await find('Alex Rivers'))
  await user.click(await find('Low Tide'))
  await screen.findByText('Gulls')
  await user.click(screen.getByText('Gulls'))
  expect(rowOf('Gulls')).toHaveFocus()
  expect(player.append).not.toHaveBeenCalled()
  await user.dblClick(screen.getByText('Gulls'))
  await waitFor(() => expect(player.append).toHaveBeenCalledWith([2]))
})

test('arrows open and close, Enter appends, and headings are passed over', async () => {
  const user = userEvent.setup()
  show()
  await find('Alex Rivers')
  const headings = screen.getAllByRole('heading').map((one) => one.textContent)
  expect(headings).toEqual(['A', 'J'])
  expect(screen.queryByRole('button', { name: 'A' })).not.toBeInTheDocument()

  void act(() => rowOf('Alex Rivers').focus())
  await user.keyboard('{ArrowDown}')
  expect(rowOf('Jordan Vale')).toHaveFocus()
  await user.keyboard('{ArrowUp}')
  expect(rowOf('Alex Rivers')).toHaveFocus()
  await user.keyboard('{ArrowRight}')
  await find('Low Tide')
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'true')
  await user.keyboard('{ArrowLeft}')
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'false')
  await user.keyboard('{Enter}')
  await waitFor(() => expect(player.append).toHaveBeenCalledWith([1, 2]))

  // After a click the focus is on the row's content: Enter still appends.
  await user.click(open('Jordan Vale'))
  await user.keyboard('{Enter}')
  await waitFor(() => expect(player.append).toHaveBeenCalledTimes(2))
  expect(open('Jordan Vale')).toHaveAttribute('aria-expanded', 'true')
})

test('a mouse drag carries the ids, once they are there', async () => {
  let answer!: (value: object) => void
  idsAnswer = () => new Promise((resolve) => (answer = resolve))
  show()
  const alex = await find('Alex Rivers')
  const data = { setData: vi.fn(), effectAllowed: 'none' }
  fireEvent.pointerDown(alex, { pointerType: 'mouse', button: 0 })
  expect(asked('/api/collection/track-ids')).toHaveLength(1)
  expect(fireEvent.dragStart(alex, { dataTransfer: data })).toBe(false)
  expect(data.setData).not.toHaveBeenCalled()
  await waitFor(() => expect(toast()).toContain('Still getting the tracks'))

  await act(async () => {
    answer({ ids: [4, 5] })
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  fireEvent.pointerDown(alex, { pointerType: 'mouse', button: 0 })
  expect(fireEvent.dragStart(alex, { dataTransfer: data })).toBe(true)
  expect(data.setData).toHaveBeenCalledWith(DRAG_TYPE, '[4,5]')
  expect(DRAG_TYPE).toBe('application/x-fig-tracks')
})

test('a finger does not drag', async () => {
  show()
  const alex = await find('Alex Rivers')
  const data = { setData: vi.fn() }
  fireEvent.pointerDown(alex, { pointerType: 'touch', button: 0 })
  expect(fireEvent.dragStart(alex, { dataTransfer: data })).toBe(false)
  expect(data.setData).not.toHaveBeenCalled()
  expect(requests.filter((url) => url.pathname.endsWith('track-ids'))).toHaveLength(0)
})

test.each([
  [{ state: 'scanning', trackCount: 0 }, /being scanned/],
  [{ state: 'unavailable', trackCount: 0 }, /library is unavailable/],
  [{ state: 'idle', trackCount: 0 }, /collection is empty/],
  [404, /collection is empty/],
] as const)('an empty collection with status %j says why', async (answer, text) => {
  server = () => ({ nodes: [] })
  libraryStatus = answer
  show()
  expect(await screen.findByText(text)).toBeInTheDocument()
})

test('a scan that is running is asked about again, and its music appears', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  server = () => ({ nodes: [] })
  libraryStatus = { state: 'scanning', trackCount: 0 }
  show()
  await screen.findByText(/being scanned/)
  server = library
  await tick(5100)
  expect(await find('Alex Rivers')).toBeInTheDocument()
})

test('a filter with no results offers to clear it', async () => {
  const user = userEvent.setup()
  server = (path, params) => (params.has('filter') ? { nodes: [] } : library(path, params))
  show()
  await find('Alex Rivers')
  type('zzz')
  expect(await screen.findByText('Nothing matches the filter.')).toBeInTheDocument()
  await user.click(
    within(screen.getByText('Nothing matches the filter.').parentElement!).getByRole('button', {
      name: 'Clear filter',
    }),
  )
  expect(open('Alex Rivers')).toBeInTheDocument()
  expect(filter()).toHaveValue('')
})

test('the filter help shows five examples', async () => {
  const user = userEvent.setup()
  show()
  await user.click(screen.getByRole('button', { name: 'Filter help' }))
  const help = screen.getByRole('dialog', { name: 'Filter examples' })
  expect(help.querySelectorAll('code')).toHaveLength(5)
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('says it is loading only after 200 ms, and offers to try again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let fail!: (value: number) => void
  server = () => new Promise((resolve) => (fail = resolve as unknown as typeof fail))
  show()
  await tick(100)
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  await tick(150)
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  server = () => 500
  await act(async () => {
    fail(0)
    await vi.advanceTimersByTimeAsync(10)
  })
  resetCollection()
})

test('a failed tree and a failed level each have a Retry button', async () => {
  const user = userEvent.setup()
  server = () => 500
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('It broke.')
  server = (path, params) => (path.length ? 500 : library(path, params))
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  await user.click(await find('Alex Rivers'))
  expect(await screen.findByText('It broke.')).toBeInTheDocument()
  server = library
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await find('Low Tide')).toBeInTheDocument()
})

test('keeps the tree, the place, and the filter while it is away', async () => {
  const user = userEvent.setup()
  server = (path, params) => {
    if (path.length) return library(path, params)
    return { nodes: Array.from({ length: 100 }, (_, i) => node(`k${i}`, `Band ${i}`)) }
  }
  const first = show()
  await user.click(await find('Band 0'))
  await find('Low Tide')
  type('tide')
  await waitFor(() => expect(asked().at(-1)!.get('filter')).toBe('tide'))
  await waitFor(() => expect(screen.queryByText('Loading…')).not.toBeInTheDocument())
  const list = () => screen.getByRole('list', { name: 'Collection tree' })
  await waitFor(() => expect(list().scrollTop).toBe(0))
  list().scrollTop = 800
  fireEvent.scroll(list())
  first.unmount()
  const before = requests.length
  show()
  expect(filter()).toHaveValue('tide')
  expect(list().scrollTop).toBe(800)
  expect(requests).toHaveLength(before)
  // The filter is for this visit only.
  expect(JSON.stringify({ ...localStorage })).not.toContain('tide')
})

test('the header opens the saved playlists', async () => {
  const user = userEvent.setup()
  show()
  await user.click(screen.getByRole('button', { name: 'Playlists' }))
  expect(visiblePane.value).toBe('playlists')
  void act(() => showPane('collection'))
})

test('1,000 open artists render only the rows near the screen', async () => {
  server = (path) => {
    if (path.length === 0) {
      return { nodes: Array.from({ length: 1000 }, (_, i) => node(`k${i}`, `Band ${i}`)) }
    }
    return { nodes: [node(`${path[0]}-a`, `Record of ${path[0]}`, { divider: 'R' })] }
  }
  const user = userEvent.setup()
  show()
  await find('Band 0')
  const { opened } = await import('./store')
  void act(() => {
    opened.value = new Set(Array.from({ length: 1000 }, (_, i) => JSON.stringify([`k${i}`])))
  })
  expect(screen.getAllByRole('listitem').length).toBeLessThan(40)
  await user.click(open('Band 1'))
  expect(screen.getAllByRole('listitem').length).toBeLessThan(40)
})

test('a level that arrives meanwhile does not lose the ids of a press', async () => {
  const user = userEvent.setup()
  show()
  const alex = await find('Alex Rivers')
  fireEvent.pointerDown(alex, { pointerType: 'mouse', button: 0 })
  await user.keyboard('[Tab]')
  void act(() => rowOf('Jordan Vale').focus())
  await user.keyboard('{ArrowRight}')
  await find('Low Tide')
  const data = { setData: vi.fn(), effectAllowed: 'none' }
  expect(fireEvent.dragStart(alex, { dataTransfer: data })).toBe(true)
  expect(data.setData).toHaveBeenCalledWith(DRAG_TYPE, '[1,2]')
})

const scanned = (finishedAt: number, state = 'idle') => ({ state, lastScan: { finishedAt } })
const statusAsked = () => asked('/api/library/status').length

const grown: Server = (path, params) =>
  path.length === 0
    ? { nodes: [...(library(path, params) as { nodes: CollectionNode[] }).nodes, node('k-sam', 'Sam Reed')] }
    : library(path, params)

function setHidden(hidden: boolean) {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(hidden ? 'hidden' : 'visible')
  void act(() => void document.dispatchEvent(new Event('visibilitychange')))
}

async function showScanned(answer: Answer = scanned(100)) {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  libraryStatus = answer
  show()
  await find('Alex Rivers')
  await tick(10)
}

test('a scan that finished since the tree was loaded loads it again, where it was', async () => {
  await showScanned()
  const before = libraryChanged.value
  fireEvent.click(open('Alex Rivers'))
  await find('Low Tide k-alex')
  const list = screen.getByRole('list', { name: 'Collection tree' })
  fireEvent.scroll(list, { target: { scrollTop: 30 } })
  server = grown
  libraryStatus = scanned(200)
  await tick(61_000)
  expect(await find('Sam Reed')).toBeInTheDocument()
  expect(open('Alex Rivers')).toHaveAttribute('aria-expanded', 'true')
  expect(libraryChanged.value).toBe(before + 1)
  expect(open('Low Tide k-alex')).toBeInTheDocument()
  expect(screen.getByRole('list', { name: 'Collection tree' })).toBe(list)
  expect(list.scrollTop).toBe(30)
  // Once is enough.
  const trees = asked().length
  await tick(120_000)
  expect(asked()).toHaveLength(trees)
})

test('the status is asked about once a minute, and only while the page is visible', async () => {
  await showScanned()
  expect(statusAsked()).toBe(1)
  await tick(59_000)
  expect(statusAsked()).toBe(1)
  await tick(2000)
  expect(statusAsked()).toBe(2)
  setHidden(true)
  await tick(300_000)
  expect(statusAsked()).toBe(2)
  setHidden(false)
  await tick(10)
  expect(statusAsked()).toBe(3)
  setHidden(true)
  setHidden(false)
  await tick(10)
  expect(statusAsked()).toBe(3)
  vi.restoreAllMocks()
})

test('a running scan is followed every few seconds only while the pane is showing', async () => {
  await showScanned(scanned(100, 'scanning'))
  await tick(5100)
  expect(statusAsked()).toBe(2)
  void act(() => showPane('context'))
  await tick(30_000)
  expect(statusAsked()).toBe(2)
  server = grown
  libraryStatus = scanned(200)
  void act(() => showPane('collection'))
  await tick(10)
  expect(statusAsked()).toBe(3)
  expect(await find('Sam Reed')).toBeInTheDocument()
})

test.each([[404], [{ lastScan: 'soon' }], [{ state: 7 }]] as const)(
  'a status of %j leaves the tree alone',
  async (answer) => {
    await showScanned()
    const trees = asked().length
    libraryStatus = answer
    await tick(61_000)
    expect(statusAsked()).toBe(2)
    expect(asked()).toHaveLength(trees)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  },
)

test('a tree that could not be loaded again stays, and is tried again', async () => {
  await showScanned()
  server = () => 500
  libraryStatus = scanned(200)
  await tick(61_000)
  expect(open('Alex Rivers')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  server = grown
  await tick(60_000)
  expect(await find('Sam Reed')).toBeInTheDocument()
})

test('the unfiltered tree is loaded again after a scan that ran during a filter', async () => {
  await showScanned()
  type('alex')
  await tick(300)
  server = grown
  libraryStatus = scanned(200)
  await tick(61_000)
  await find('Sam Reed')
  type('')
  await tick(300)
  expect(await find('Sam Reed')).toBeInTheDocument()
})

test('a drag after a scan asks for the ids again', async () => {
  await showScanned()
  const press = () =>
    fireEvent.pointerDown(open('Alex Rivers'), { pointerType: 'mouse', button: 0 })
  press()
  press()
  expect(asked('/api/collection/track-ids')).toHaveLength(1)
  libraryStatus = scanned(200)
  await tick(61_000)
  press()
  expect(asked('/api/collection/track-ids')).toHaveLength(2)
})
