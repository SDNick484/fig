import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { DRAG_TYPE, run } from '../collection/actions'
import { layoutKind } from '../layout/panes'
import { commands } from '../player/commands'
import { player } from '../player/store'
import { resize } from '../testResizeObserver'
import { dismissToast, Toaster } from '../ui/Toast'
import { chosenColumns } from './columns'
import { track } from './fixtures'
import { PlaylistPane } from './PlaylistPane'

interface Call {
  method: string
  path: string
  body: unknown
}
type Reply = { status?: number; body?: unknown }

let calls: Call[] = []
/** Answers by "METHOD path". */
let routes: Record<string, (call: Call) => Reply | Promise<Reply>> = {}
/** Track ids the server does not answer for yet. */
let slow = false

const titles: Record<number, string> = { 1: 'Cedar', 2: 'Alder', 3: 'Birch', 4: 'Dogwood' }

function server() {
  calls = []
  routes = {}
  slow = false
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const call = {
        method: init.method ?? 'GET',
        path: input,
        body: typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined,
      }
      calls.push(call)
      const route = routes[`${call.method} ${call.path}`]
      let reply: Reply = { status: 404, body: { error: { code: 'not_found', message: 'Not found' } } }
      if (route) reply = await route(call)
      else if (call.path.startsWith('/api/tracks?')) {
        if (slow) await new Promise(() => {})
        const ids = call.path.split('=')[1]!.split(',').map(Number)
        const tracks = ids
          .filter((id) => id !== 99)
          .map((id) => track(id, { title: titles[id] ?? `Song ${id}`, lengthMs: 200_000 }))
        reply = { body: { tracks } }
      } else if (call.path === '/api/device/state') {
        reply = call.method === 'GET' ? { body: null } : { status: 204 }
      } else if (call.path === '/api/playlists') {
        reply = { body: call.method === 'GET' ? { playlists: [] } : { id: 12, revision: 1 } }
      }
      const { status = 200, body } = reply
      return new Response(status === 204 ? null : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
}

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 0)))
const sent = (key: string) => calls.filter((call) => `${call.method} ${call.path}` === key)
let profile = 0
const playRow = vi.fn()
let realPlayRow: typeof player.playRow

beforeEach(async () => {
  server()
  layoutKind.value = 'wide'
  realPlayRow = player.playRow
  player.playRow = playRow
  await act(() => {
    profileId.value = ++profile
  })
  await settle()
})

afterEach(() => {
  player.playRow = realPlayRow
  profileId.value = null
  dismissToast()
  chosenColumns.value = ['number', 'title', 'artist', 'album', 'mood', 'rating', 'length']
  playRow.mockClear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

async function show(ids: number[] = [1, 2, 3], from?: { name: string }) {
  const user = userEvent.setup()
  const view = render(
    <>
      <PlaylistPane />
      <Toaster />
    </>,
  )
  await act(() => {
    if (ids.length) {
      commands.current.replace(ids, from && { playlistId: 7, revision: 3, name: from.name })
    }
  })
  await settle()
  return { user, ...view }
}

const pane = () => screen.getByRole('region', { name: 'Playlist' })
const items = () => within(pane()).queryAllByRole('listitem')
const rowOf = (title: string) => within(pane()).getByText(title).closest<HTMLElement>('.fig-playlist-row')!
const names = () =>
  player.working.value.rows.map((row) => player.tracks.all.peek().get(row.trackId)!.title)
const keyOf = (index: number) => player.working.value.rows[index]!.key
const button = (name: string | RegExp) => within(pane()).getByRole('button', { name })
const toast = () => screen.getAllByRole('status').map((one) => one.textContent).join('')

type User = ReturnType<typeof userEvent.setup>
async function choose(user: User, title: string, item: string | RegExp) {
  await user.click(button(`Actions for ${title}`))
  await user.click(screen.getByRole('menuitem', { name: item }))
  await settle()
}

test('shows the first seven columns, and keeps the choice of this device', async () => {
  const { user } = await show()
  const head = () => screen.getByRole('group', { name: 'Columns' }).textContent
  expect(head()).toBe('#TitleArtistAlbumMoodRatingLength')
  expect(rowOf('Cedar').textContent).toContain('3:20')
  await user.click(button('Choose columns'))
  await user.click(screen.getByRole('menuitem', { name: 'Year' }))
  await settle()
  expect(head()).toContain('Year')
  expect(rowOf('Cedar').textContent).toContain('2000')
  expect(JSON.parse(localStorage.getItem('fig.playlistColumns')!)).toContain('year')
})

test('damaged column storage gives the default', async () => {
  localStorage.setItem('fig.playlistColumns', '{"not": "a list"')
  vi.resetModules()
  const fresh = await import('./columns')
  expect(fresh.chosenColumns.value).toEqual([
    'number', 'title', 'artist', 'album', 'mood', 'rating', 'length',
  ])
})

test('under 700 px rows have two lines, with sorting in a menu', async () => {
  const { user } = await show()
  await act(() => resize(pane(), 390, 600))
  expect(screen.queryByRole('group', { name: 'Columns' })).not.toBeInTheDocument()
  expect(items()[0]!.style.height).toBe('52px')
  expect(rowOf('Cedar').querySelector('.fig-playlist-lines')!.textContent).toBe('CedarAlex')
  await user.click(button('Sort'))
  await user.click(screen.getByRole('menuitem', { name: 'Title' }))
  await settle()
  expect(names()).toEqual(['Alder', 'Birch', 'Cedar'])
})

test('a tap plays on touch, and a mouse needs a double-click or Enter', async () => {
  await show()
  const row = rowOf('Alder')
  fireEvent.pointerDown(row, { pointerType: 'mouse', button: 0 })
  fireEvent.click(row)
  expect(playRow).not.toHaveBeenCalled()
  fireEvent.dblClick(row)
  expect(playRow).toHaveBeenLastCalledWith(keyOf(1))
  playRow.mockClear()
  fireEvent.keyDown(items()[0]!, { key: 'Enter' })
  expect(playRow).toHaveBeenLastCalledWith(keyOf(0))
  playRow.mockClear()
  fireEvent.pointerDown(row, { pointerType: 'touch', button: 0 })
  fireEvent.click(row)
  expect(playRow).toHaveBeenCalledExactlyOnceWith(keyOf(1))
})

test('the menu queues, marks stop-after, rates, and removes', async () => {
  const { user } = await show()
  routes['PUT /api/tracks/2/rating'] = () => ({
    body: { playCount: 0, skipCount: 0, score: null, rating: 8, firstPlayed: null, lastPlayed: null },
  })
  await choose(user, 'Alder', 'Queue')
  expect(within(rowOf('Alder')).getByRole('img', { name: 'Queued, number 1' })).toBeInTheDocument()
  await choose(user, 'Birch', 'Stop after this track')
  expect(within(rowOf('Birch')).getByRole('img', { name: 'Stops after this track' })).toBeInTheDocument()
  await user.click(button('Actions for Alder'))
  screen.getByRole('slider', { name: 'Rate' }).focus()
  await user.keyboard('{ArrowRight}{Escape}')
  await settle()
  expect(sent('PUT /api/tracks/2/rating')[0]!.body).toEqual({ rating: 1 })
  await choose(user, 'Cedar', 'Remove')
  expect(names()).toEqual(['Alder', 'Birch'])
})

test('Play next in the menu puts a row at the front of the queue', async () => {
  const { user } = await show()
  await choose(user, 'Alder', 'Queue')
  await choose(user, 'Birch', 'Play next')
  expect(within(rowOf('Birch')).getByRole('img', { name: 'Queued, number 1' })).toBeInTheDocument()
  expect(within(rowOf('Alder')).getByRole('img', { name: 'Queued, number 2' })).toBeInTheDocument()
})

test('the stars of a row rate it, and do not play or drag it', async () => {
  const { user } = await show()
  routes['PUT /api/tracks/2/rating'] = () => ({
    body: { playCount: 0, skipCount: 0, score: null, rating: 8, firstPlayed: null, lastPlayed: null },
  })
  const stars = within(rowOf('Alder')).getByRole('slider', { name: 'Rating of Alder' })
  stars.getBoundingClientRect = () => ({ left: 0, width: 80 }) as DOMRect
  fireEvent.pointerDown(stars, { pointerId: 1, pointerType: 'touch', button: 0 })
  fireEvent.click(stars, { clientX: 60, detail: 1 })
  await settle()
  expect(sent('PUT /api/tracks/2/rating').map((call) => call.body)).toEqual([{ rating: 8 }])
  expect(stars).toHaveAttribute('aria-valuetext', '4 of 5 stars')
  // A mouse that moves on after a press on the stars does not take the row along.
  fireEvent.pointerDown(stars, { pointerId: 1, pointerType: 'mouse', button: 0, clientY: 60 })
  await pointer('pointermove', 150)
  await pointer('pointerup', 150)
  fireEvent.dblClick(stars)
  expect(names()).toEqual(['Cedar', 'Alder', 'Birch'])
  expect(playRow).not.toHaveBeenCalled()

  // While rows are being selected, a tap on the stars selects like one beside them.
  await choose(user, 'Cedar', 'Select')
  expect(within(rowOf('Alder')).queryByRole('slider')).not.toBeInTheDocument()
  fireEvent.click(within(rowOf('Alder')).getByRole('img', { name: '4 of 5 stars' }))
  await settle()
  expect(pane()).toHaveTextContent('2 selected')
  expect(sent('PUT /api/tracks/2/rating')).toHaveLength(1)
})

test('marks the current row and dims a missing one', async () => {
  await show([1, 99])
  await act(() => player.dispatch({ type: 'setCurrent', key: keyOf(0) }))
  expect(rowOf('Cedar')).toHaveClass('fig-current')
  expect(rowOf('Cedar')).toHaveAttribute('aria-current', 'true')
  expect(rowOf('Missing track')).toHaveClass('fig-dim')
  expect(rowOf('Missing track')).not.toHaveClass('fig-current')
})

test('a row whose track is not here yet keeps its place', async () => {
  slow = true
  await show()
  expect(items()).toHaveLength(3)
  expect(items()[0]!.style.height).toBe('40px')
  expect(within(items()[0]!).getByRole('img', { name: 'Loading' })).toBeInTheDocument()
})

test('select mode queues and removes the selected rows that are shown', async () => {
  const { user } = await show([1, 2, 3, 4])
  await choose(user, 'Cedar', 'Select')
  fireEvent.click(rowOf('Birch'))
  await settle()
  expect(pane()).toHaveTextContent('2 selected')
  await user.type(screen.getByRole('searchbox', { name: 'Filter the playlist' }), 'birch')
  await settle()
  expect(pane()).toHaveTextContent('1 selected')
  await user.click(button('Queue'))
  await settle()
  expect(player.working.value.queue).toEqual([keyOf(2)])
  await user.click(button('Remove'))
  await settle()
  expect(names()).toEqual(['Cedar', 'Alder', 'Dogwood'])
  await user.click(button('Done'))
  expect(screen.queryByRole('toolbar')).not.toBeInTheDocument()
})

test('Play next in select mode puts the selected rows before the queue, in their order', async () => {
  const { user } = await show([1, 2, 3, 4])
  await choose(user, 'Cedar', 'Queue')
  const [cedar] = player.working.value.queue
  await choose(user, 'Birch', 'Select')
  fireEvent.click(rowOf('Alder'))
  await settle()
  await user.click(button('Play next'))
  const { queue, rows } = player.working.value
  const chosen = rows.filter((row) => queue.includes(row.key) && row.key !== cedar)
  expect(chosen).toHaveLength(2)
  expect(queue).toEqual([...chosen.map((row) => row.key), cedar])
})

test('Move up and Move down move the selected rows as one', async () => {
  const { user } = await show([1, 2, 3, 4])
  await choose(user, 'Alder', 'Select')
  fireEvent.click(rowOf('Birch'))
  await settle()
  await user.click(button('Move up'))
  await settle()
  expect(names()).toEqual(['Alder', 'Birch', 'Cedar', 'Dogwood'])
  await user.click(button('Move down'))
  await settle()
  await user.click(button('Move down'))
  await settle()
  expect(names()).toEqual(['Cedar', 'Dogwood', 'Alder', 'Birch'])
  expect(button('Done')).toBeInTheDocument()
})

/** The list is at the top of the screen and 200 px high. */
function layOut() {
  const list = within(pane()).getByRole('list')
  list.getBoundingClientRect = () => ({ top: 0, bottom: 200 }) as DOMRect
  return list
}
const pointer = (type: string, clientY: number) =>
  act(() => {
    window.dispatchEvent(new PointerEvent(type, { pointerId: 1, clientY }))
  })
const press = (element: Element, clientY: number, pointerType = 'touch') =>
  fireEvent.pointerDown(element, { pointerId: 1, pointerType, button: 0, clientY })

test('dragging a handle moves the selected rows', async () => {
  const { user } = await show([1, 2, 3, 4])
  await choose(user, 'Cedar', 'Select')
  fireEvent.click(rowOf('Alder'))
  await settle()
  layOut()
  press(button('Drag Cedar'), 20)
  await pointer('pointermove', 165)
  expect(screen.getByTestId('drop-line')).toHaveAttribute('data-index', '4')
  await pointer('pointerup', 165)
  await settle()
  expect(names()).toEqual(['Birch', 'Dogwood', 'Cedar', 'Alder'])
  expect(screen.queryByTestId('drop-line')).not.toBeInTheDocument()
})

test('a mouse drags a row itself, and a finger on the row only scrolls', async () => {
  await show([1, 2, 3, 4])
  layOut()
  press(rowOf('Cedar'), 20)
  await pointer('pointermove', 100)
  await pointer('pointerup', 100)
  expect(screen.queryByTestId('drop-line')).not.toBeInTheDocument()
  expect(names()[0]).toBe('Cedar')
  press(rowOf('Cedar'), 20, 'mouse')
  await pointer('pointermove', 85)
  await pointer('pointerup', 85)
  await settle()
  expect(names()).toEqual(['Alder', 'Cedar', 'Birch', 'Dogwood'])
})

test('dragging near an edge scrolls the list', async () => {
  const { user } = await show(Array.from({ length: 40 }, (_, i) => i + 1))
  await choose(user, 'Cedar', 'Select')
  const list = layOut()
  vi.useFakeTimers()
  press(button('Drag Cedar'), 20)
  await pointer('pointermove', 190)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300)
  })
  expect(list.scrollTop).toBeGreaterThan(50)
  await pointer('pointercancel', 190)
  const stopped = list.scrollTop
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300)
  })
  expect(list.scrollTop).toBe(stopped)
})

test('the filter hides rows without touching the playlist, and stops moving by drag', async () => {
  const { user } = await show([1, 2, 3])
  const before = player.working.value
  await user.type(screen.getByRole('searchbox', { name: 'Filter the playlist' }), 'ALD')
  await settle()
  expect(items()).toHaveLength(1)
  expect(player.working.value).toBe(before)
  expect(pane()).toHaveTextContent('1 of 3 tracks shown. Clear the filter to move rows.')
  layOut()
  press(rowOf('Alder'), 20, 'mouse')
  await pointer('pointermove', 100)
  expect(screen.queryByTestId('drop-line')).not.toBeInTheDocument()
  await user.click(button('Actions for Alder'))
  expect(screen.getByRole('menuitem', { name: 'Move up' })).toBeDisabled()
})

test('a heading sorts, again reverses, and Undo takes it back', async () => {
  const { user } = await show()
  await user.click(button('Sort by Title'))
  await settle()
  expect(names()).toEqual(['Alder', 'Birch', 'Cedar'])
  await user.click(button('Sort by Title'))
  await settle()
  expect(names()).toEqual(['Cedar', 'Birch', 'Alder'])
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(names()).toEqual(['Alder', 'Birch', 'Cedar'])
})

test('Undo appears after removing and clearing', async () => {
  const { user } = await show()
  await choose(user, 'Alder', 'Remove')
  expect(toast()).toContain('Removed 1 track')
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(names()).toEqual(['Cedar', 'Alder', 'Birch'])
  await user.click(button('Clear'))
  await settle()
  expect(items()).toHaveLength(0)
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(items()).toHaveLength(3)
})

test('Undo appears after Replace playlist from the collection', async () => {
  const { user } = await show()
  await act(() => run({ id: 1 } as Parameters<typeof run>[0], { trackId: 4 }, 'replace'))
  await settle()
  expect(names()).toEqual(['Dogwood'])
  expect(toast()).toContain('Replaced the playlist')
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(names()).toEqual(['Cedar', 'Alder', 'Birch'])
})

test('the header names the saved playlist and says when it changed', async () => {
  const { user } = await show([1, 2], { name: 'Trees' })
  const heading = () => within(pane()).getByRole('heading').textContent
  expect(heading()).toBe('Trees')
  await choose(user, 'Cedar', 'Remove')
  expect(heading()).toBe('Trees (changed)')
})

const stale = () => ({
  status: 409,
  body: { error: { code: 'stale_revision', message: 'Changed' }, revision: 9 },
})

test('Save sends the rows and the revision they came from', async () => {
  const { user } = await show([1, 2], { name: 'Trees' })
  let answer!: (reply: Reply) => void
  routes['PUT /api/playlists/7'] = () => new Promise<Reply>((resolve) => (answer = resolve))
  await user.click(button('Save'))
  expect(sent('PUT /api/playlists/7')[0]!.body).toEqual({ trackIds: [1, 2], baseRevision: 3 })
  // Changed while the save is on its way.
  await act(() => player.dispatch({ type: 'append', trackIds: [3] }))
  answer({ body: { revision: 4 } })
  await settle()
  expect(player.working.value.loadedFrom).toMatchObject({ revision: 4 })
  expect(within(pane()).getByRole('heading').textContent).toBe('Trees (changed)')
  expect(sent('GET /api/playlists')).toHaveLength(1)
})

test('a 409 on Save offers Replace', async () => {
  const { user } = await show([1, 2], { name: 'Trees' })
  routes['PUT /api/playlists/7'] = stale
  await user.click(button('Save'))
  await settle()
  expect(pane()).toHaveTextContent('Trees has changed since you loaded it.')
  routes['PUT /api/playlists/7'] = () => ({ body: { revision: 10 } })
  await user.click(button('Replace'))
  await settle()
  expect(sent('PUT /api/playlists/7')[1]!.body).toEqual({ trackIds: [1, 2], baseRevision: 9 })
  expect(player.working.value.loadedFrom).toMatchObject({ revision: 10 })
})

test.each([
  ['a 409', stale],
  ['a deleted playlist', () => ({ status: 404, body: { error: { code: 'not_found', message: 'No' } } })],
])('%s offers Save as', async (_, reply) => {
  const { user } = await show([1, 2], { name: 'Trees' })
  routes['PUT /api/playlists/7'] = reply
  await user.click(button('Save'))
  await settle()
  await user.click(within(pane()).getAllByRole('button', { name: 'Save as' })[1]!)
  const input = screen.getByRole('textbox', { name: 'Name of the new playlist' })
  await user.clear(input)
  await user.type(input, 'Shrubs')
  await user.click(within(input.closest('form')!).getByRole('button', { name: 'Save' }))
  await settle()
  expect(sent('POST /api/playlists')[0]!.body).toEqual({ name: 'Shrubs', trackIds: [1, 2] })
  expect(player.working.value.loadedFrom).toEqual({ playlistId: 12, name: 'Shrubs', revision: 1 })
  expect(within(pane()).getByRole('heading').textContent).toBe('Shrubs')
  expect(sent('GET /api/playlists')).toHaveLength(1)
})

test('Save on a playlist that is not saved asks for a name', async () => {
  const { user } = await show([1])
  await user.click(button('Save'))
  expect(screen.getByRole('textbox', { name: 'Name of the new playlist' })).toHaveFocus()
})

test('a save answered after another playlist took over does not rename it', async () => {
  const { user } = await show([1, 2], { name: 'Trees' })
  let answer!: (reply: Reply) => void
  routes['PUT /api/playlists/7'] = () => new Promise<Reply>((resolve) => (answer = resolve))
  await user.click(button('Save'))
  await act(() => commands.current.replace([3]))
  answer({ body: { revision: 4 } })
  await settle()
  expect(player.working.value.loadedFrom).toBeNull()
})

function transfer(ids: number[]) {
  return { types: [DRAG_TYPE], getData: () => JSON.stringify(ids), dropEffect: 'none' }
}
function dropAt(clientY: number, ids: number[]) {
  const body = screen.getByTestId('playlist-body')
  for (const type of ['dragOver', 'drop'] as const) {
    const event = new MouseEvent(type.toLowerCase(), { bubbles: true, cancelable: true, clientY })
    Object.defineProperty(event, 'dataTransfer', { value: transfer(ids) })
    fireEvent(body, event)
  }
}

test('tracks from the collection drop where they are let go, or at the end', async () => {
  await show([1, 2])
  layOut()
  dropAt(45, [3])
  await settle()
  expect(names()).toEqual(['Cedar', 'Birch', 'Alder'])
  dropAt(190, [4])
  await settle()
  expect(names()).toEqual(['Cedar', 'Birch', 'Alder', 'Dogwood'])
  await act(() => player.undo())
  expect(names()).toEqual(['Cedar', 'Birch', 'Alder'])
})

test('tracks can be dropped on an empty playlist', async () => {
  await show([])
  dropAt(10, [1, 2])
  await settle()
  expect(names()).toEqual(['Cedar', 'Alder'])
})

test('the footer counts the tracks and their time, with shuffle and repeat on a phone', async () => {
  await show([1, 2, 3])
  const footer = () => pane().querySelector('footer')!
  expect(footer()).toHaveTextContent('3 tracks10 minutes')
  expect(within(footer()).queryByRole('button', { name: 'Shuffle off' })).not.toBeInTheDocument()
  await act(() => {
    layoutKind.value = 'phone'
  })
  expect(within(footer()).getByRole('button', { name: 'Shuffle off' })).toBeInTheDocument()
  expect(within(footer()).getByRole('button', { name: 'Repeat off' })).toBeInTheDocument()
})

test('5,000 rows render only those near the screen', async () => {
  await show(Array.from({ length: 5000 }, (_, i) => i + 1))
  expect(pane()).toHaveTextContent('5000 tracks')
  expect(items().length).toBeLessThan(40)
})

test('the list follows the song until the listener scrolls away from it', async () => {
  await show(Array.from({ length: 100 }, (_, i) => i + 1))
  const list = within(pane()).getByRole('list')
  const play = async (index: number) => {
    await act(() => player.dispatch({ type: 'setCurrent', key: keyOf(index) }))
    await settle()
  }
  await play(0)
  expect(list.scrollTop).toBe(0)
  await play(50)
  expect(list.scrollTop).toBe(50 * 40 - 200)
  fireEvent.scroll(list, { target: { scrollTop: 0 } })
  await play(60)
  expect(list.scrollTop).toBe(0)
})
