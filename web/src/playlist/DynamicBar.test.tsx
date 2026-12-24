import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { DRAG_TYPE } from '../collection/actions'
import { layoutKind } from '../layout/panes'
import { player } from '../player/store'
import type { NextBody } from '../player/testPlayer'
import { fakeServer } from '../playlists/testServer'
import { dismissToast, Toaster } from '../ui/Toast'
import { track } from './fixtures'
import { PlaylistPane } from './PlaylistPane'

const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
let profile = 500
let next: (body: NextBody) => { status?: number; body?: unknown }
let fake: ReturnType<typeof fakeServer>

beforeEach(async () => {
  layoutKind.value = 'wide'
  next = ({ count, recent }) => {
    const last = Math.max(0, ...recent)
    return { body: { trackIds: range(last + 1, last + count) } }
  }
  fake = fakeServer({
    'GET /api/device/state': () => ({ body: null }),
    'PUT /api/device/state': () => ({ status: 204 }),
    'GET /api/playlists': () => ({ body: { playlists: [] } }),
    'POST /api/playlists': () => ({ body: { id: 12, revision: 1 } }),
    'POST /api/smart/3/next': (call) => next(call.body as NextBody),
  })
  // The path holds the ids.
  const answer = globalThis.fetch
  vi.stubGlobal('fetch', (input: string, init?: RequestInit) => {
    if (!input.startsWith('/api/tracks?')) return answer(input, init)
    const tracks = input.split('=')[1]!.split(',').map((id) => track(Number(id)))
    return Promise.resolve(
      new Response(JSON.stringify({ tracks }), { headers: { 'Content-Type': 'application/json' } }),
    )
  })
  await act(() => {
    profileId.value = ++profile
  })
  await settle()
})
afterEach(() => {
  profileId.value = null
  dismissToast()
  vi.unstubAllGlobals()
})

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 0)))
const pane = () => screen.getByRole('region', { name: 'Playlist' })
const bar = () => screen.queryByRole('group', { name: 'Endless playlist' })
const button = (name: string) => within(pane()).getByRole('button', { name })
const ids = () => player.working.value.rows.map((row) => row.trackId)
const keyOf = (id: number) => player.working.value.rows.find((row) => row.trackId === id)!.key
const rowOf = (id: number) =>
  within(pane()).getByText(`Song ${id}`).closest<HTMLElement>('.fig-playlist-row')!
const press = async (user: User, name: string) => {
  await user.click(button(name))
  await settle()
}
type User = ReturnType<typeof userEvent.setup>

/** An endless list in place of songs 101 to 103, with song `playing` current. */
async function show(playing = 3, first = range(1, 16)) {
  const user = userEvent.setup()
  render(
    <>
      <PlaylistPane />
      <Toaster />
    </>,
  )
  await act(() => {
    player.dispatch({ type: 'append', trackIds: [101, 102, 103] })
    player.dispatch({ type: 'startDynamic', playlistId: 3, name: 'Never played', trackIds: first })
  })
  for (let id = 1; id <= playing; id++) {
    await act(() => player.dispatch({ type: 'setCurrent', key: keyOf(id) }))
    await settle()
  }
  return user
}

test('the bar names the list, and only an endless one has it', async () => {
  const user = await show()
  expect(bar()).toHaveTextContent('Never played, endless')
  expect(ids()).toEqual(range(1, 18))
  await press(user, 'Stop adding')
  expect(bar()).not.toBeInTheDocument()
  expect(ids()).toEqual(range(1, 18))
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(bar()).toBeInTheDocument()
})

test('Refill asks for other songs, and Go back is in the menu', async () => {
  const user = await show()
  await press(user, 'Refill')
  expect(ids()).toEqual([1, 2, 3, ...range(19, 33)])
  await press(user, 'More for the endless playlist')
  await user.click(screen.getByRole('menuitem', { name: 'Go back' }))
  await settle()
  expect(ids()).toEqual([101, 102, 103])
  expect(bar()).not.toBeInTheDocument()
})

test('Go back is disabled when the earlier playlist could not be kept', async () => {
  const user = await show()
  const w = player.working.peek()
  const snapshot = { ...w, dynamic: { ...w.dynamic!, before: null } }
  await act(() => player.dispatch({ type: 'restore', snapshot }))
  await press(user, 'More for the endless playlist')
  expect(screen.getByRole('menuitem', { name: 'Go back' })).toBeDisabled()
})

test('says so when no other song matches, and when every row was removed', async () => {
  next = () => ({ body: { trackIds: [] } })
  const user = await show(1, [1])
  expect(pane()).toHaveTextContent('No other song matches, so nothing follows.')
  await act(() => player.dispatch({ type: 'remove', keys: [keyOf(1)] }))
  await settle()
  expect(pane()).toHaveTextContent('Nothing is here. Refill asks for more songs.')
  await press(user, 'Clear')
  expect(bar()).not.toBeInTheDocument()
})

test('played rows are dimmed, and the current and upcoming ones are not', async () => {
  await show()
  const dimmed = (id: number) => rowOf(id).classList.contains('fig-dynamic-played')
  expect([1, 2, 3, 4].map(dimmed)).toEqual([true, true, false, false])
  await act(() => player.dispatch({ type: 'setCurrent', key: null }))
  expect([1, 2, 3, 4].map(dimmed)).toEqual([true, true, true, false])
  await act(() => player.dispatch({ type: 'stopDynamic' }))
  expect(dimmed(1)).toBe(false)
})

test('Save is hidden, and Save as makes a normal playlist while the list goes on', async () => {
  const user = await show()
  expect(within(pane()).queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
  await user.click(button('Save as'))
  await user.type(screen.getByRole('textbox', { name: 'Name of the new playlist' }), 'Kept')
  await press(user, 'Save')
  expect(fake.sent('POST /api/playlists')).toMatchObject([{ body: { name: 'Kept', trackIds: range(1, 18) } }])
  expect(bar()).toBeInTheDocument()
  expect(player.working.value.loadedFrom).toBeNull()
})

test('Undo of a removal still works after the top-up that followed it', async () => {
  const user = await show()
  await user.click(button('Actions for Song 5'))
  await user.click(screen.getByRole('menuitem', { name: 'Remove' }))
  await settle()
  expect(ids()).toEqual([1, 2, 3, 4, ...range(6, 19)])
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await settle()
  expect(ids()).toEqual(range(1, 18))
})

test('the footer and the filter count every row, and select mode removes', async () => {
  const user = await show()
  expect(pane().querySelector('footer')).toHaveTextContent('18 tracks1 hour')
  const filter = screen.getByRole('searchbox', { name: 'Filter the playlist' })
  await user.type(filter, 'Song 1')
  await settle()
  expect(pane()).toHaveTextContent('10 of 18 tracks shown.')
  expect(rowOf(1)).toHaveClass('fig-dynamic-played')
  await user.clear(filter)
  await user.click(button('Actions for Song 4'))
  await user.click(screen.getByRole('menuitem', { name: 'Select' }))
  fireEvent.click(rowOf(6))
  expect(pane()).toHaveTextContent('2 selected')
  await press(user, 'Remove')
  expect(ids()).toEqual([1, 2, 3, 5, ...range(7, 20)])
})

/** Rows are 40 px high from the top of the screen. */
const pointer = (type: string, clientY: number) =>
  act(() => {
    window.dispatchEvent(new PointerEvent(type, { pointerId: 1, clientY }))
  })
const grab = (id: number) =>
  fireEvent.pointerDown(rowOf(id), { pointerId: 1, pointerType: 'mouse', button: 0, clientY: id * 40 - 20 })

test('an upcoming row dragged above the current one lands right after it, as the line shows', async () => {
  await show()
  grab(6)
  await pointer('pointermove', 5)
  expect(screen.getByTestId('drop-line')).toHaveAttribute('data-index', '3')
  await pointer('pointerup', 5)
  await settle()
  expect(ids().slice(0, 6)).toEqual([1, 2, 3, 6, 4, 5])
  grab(3)
  await pointer('pointermove', 300)
  expect(screen.queryByTestId('drop-line')).not.toBeInTheDocument()
  await pointer('pointerup', 300)
})

test('a played row is dragged among the played ones, or down to be heard again', async () => {
  await show()
  grab(2)
  await pointer('pointermove', 5)
  expect(screen.getByTestId('drop-line')).toHaveAttribute('data-index', '0')
  await pointer('pointerup', 5)
  await settle()
  expect(ids().slice(0, 4)).toEqual([2, 1, 3, 4])
})

test('tracks dropped above the current one go right after it', async () => {
  await show()
  const body = screen.getByTestId('playlist-body')
  const dataTransfer = { types: [DRAG_TYPE], getData: () => '[200]', dropEffect: 'none' }
  for (const type of ['dragover', 'drop']) {
    const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientY: 5 })
    Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
    fireEvent(body, event)
    if (type === 'dragover') expect(await screen.findByTestId('drop-line')).toHaveAttribute('data-index', '3')
  }
  await settle()
  expect(ids().slice(0, 5)).toEqual([1, 2, 3, 200, 4])
})

test('the menu moves no upcoming row above the current one, nor the current one', async () => {
  const user = await show()
  const disabled = async (id: number) => {
    await user.click(button(`Actions for Song ${id}`))
    const items = ['Move up', 'Move down'].map(
      (name) => screen.getByRole<HTMLButtonElement>('menuitem', { name }).disabled,
    )
    await user.keyboard('{Escape}')
    return items
  }
  expect(await disabled(2)).toEqual([false, false])
  expect(await disabled(3)).toEqual([true, true])
  expect(await disabled(4)).toEqual([true, false])
  expect(await disabled(5)).toEqual([false, false])
})
