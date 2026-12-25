import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { layoutKind, settingsOpen } from '../layout/panes'
import { commands } from '../player/commands'
import { player } from '../player/store'
import type { NextBody } from '../player/testPlayer'
import { fakeServer } from '../playlists/testServer'
import { dismissToast, Toaster } from '../ui/Toast'
import { track } from './fixtures'
import { PlaylistPane } from './PlaylistPane'
import { artistsLineClosed } from './Similar'
import type { Reason } from './working'

const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)
type Reply = { status?: number; body?: unknown }
let profile = 700
let next: (body: NextBody) => Reply | Promise<Reply>
let artists: string
const why: Record<number, Reason[]> = {
  100: [{ kind: 'similarArtist', name: '<b>Band one</b>' }, { kind: 'years' }],
}

beforeEach(async () => {
  layoutKind.value = 'wide'
  artistsLineClosed.value = false
  artists = 'off'
  next = ({ count, seeds, upcoming, recent }) => {
    const out = new Set([...seeds!, ...upcoming, ...recent])
    const trackIds = range(100, 300).filter((id) => !out.has(id)).slice(0, count)
    return { body: { trackIds, reasons: why, artists } }
  }
  fakeServer({
    'GET /api/device/state': () => ({ body: null }),
    'PUT /api/device/state': () => ({ status: 204 }),
    'POST /api/similar/next': (call) => next(call.body as NextBody),
  })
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
  settingsOpen.value = false
  dismissToast()
  vi.unstubAllGlobals()
})

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 0)))
const pane = () => screen.getByRole('region', { name: 'Playlist' })
const bar = () => screen.queryByRole('group', { name: 'Endless playlist' })
const button = (name: string) => within(pane()).getByRole('button', { name })
const ids = () => player.working.value.rows.map((row) => row.trackId)
type User = ReturnType<typeof userEvent.setup>

async function show(trackIds: number[] = [1, 2, 3], name?: string) {
  const user = userEvent.setup()
  render(
    <>
      <PlaylistPane />
      <Toaster />
    </>,
  )
  if (trackIds.length > 0) {
    await act(() => commands.current.replace(trackIds, name ? { playlistId: 7, name, revision: 1 } : undefined))
    await settle()
  }
  return user
}
async function choose(user: User, item: string, menu = 'More for the playlist') {
  await user.click(button(menu))
  await user.click(screen.getByRole('menuitem', { name: item }))
  await settle()
}
const items = async (user: User) => {
  await user.click(button('More for the playlist'))
  const found = screen.getAllByRole<HTMLButtonElement>('menuitem').map((item) => [item.textContent, item.disabled])
  await user.keyboard('{Escape}')
  return found
}

test('the menu has both, disabled in an empty list, and only the first in an endless one', async () => {
  const user = await show([])
  expect(await items(user)).toEqual([['Add similar songs', true], ['Keep playing similar songs', true]])
  await act(() => commands.current.append([1]))
  expect(await items(user)).toEqual([['Add similar songs', false], ['Keep playing similar songs', false]])
  await choose(user, 'Keep playing similar songs')
  expect(await items(user)).toEqual([['Add similar songs', false]])
})

test('the added songs are selected, so one tap removes them, and the toolbar goes with them', async () => {
  const user = await show()
  await user.type(screen.getByRole('searchbox', { name: 'Filter the playlist' }), 'Song 1')
  await choose(user, 'Add similar songs')
  expect(ids()).toEqual([1, 2, 3, ...range(100, 114)])
  expect(screen.getByRole('searchbox', { name: 'Filter the playlist' })).toHaveValue('')
  expect(pane()).toHaveTextContent('15 selected')
  expect(screen.getByRole('checkbox', { name: 'Select Song 3' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Select Song 100' })).toBeChecked()
  await user.click(button('Remove'))
  expect(ids()).toEqual([1, 2, 3])
  expect(pane()).not.toHaveTextContent('selected')
  await choose(user, 'Add similar songs')
  expect(ids()).toEqual([1, 2, 3, ...range(115, 129)])
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  expect(ids()).toEqual([1, 2, 3])
  expect(pane()).not.toHaveTextContent('selected')
})

test('a selection changed by hand stays when its rows are gone', async () => {
  const user = await show()
  await choose(user, 'Add similar songs')
  fireEvent.click(within(pane()).getByText('Song 100').closest('.fig-playlist-row')!)
  expect(pane()).toHaveTextContent('14 selected')
  await user.click(button('Remove'))
  expect(ids()).toEqual([1, 2, 3, 100])
  expect(pane()).toHaveTextContent('0 selected')
})

test('the list goes to the added songs, one row above them', async () => {
  const user = await show(range(1, 60))
  await choose(user, 'Add similar songs')
  expect(screen.getByRole('list', { name: 'Playlist tracks' }).scrollTop).toBe(59 * 40)
})

test.each([
  ['Road trip', 'Similar to Road trip, endless'],
  [undefined, 'Similar songs, endless'],
])('the header of a list named %s says: %s', async (name, header) => {
  const user = await show([1, 2, 3], name)
  await choose(user, 'Keep playing similar songs')
  expect(bar()).toHaveTextContent(header)
  await user.click(screen.getByRole('button', { name: 'Go back' }))
  await settle()
  expect(bar()).not.toBeInTheDocument()
  expect(ids()).toEqual([1, 2, 3])
})

test('with nothing that fits a message says so, and an endless list ends with a note', async () => {
  next = () => ({ body: { trackIds: [], reasons: {}, artists } })
  const user = await show([1])
  await choose(user, 'Add similar songs')
  expect(screen.getByRole('status')).toHaveTextContent('No other song fits this playlist.')
  expect(ids()).toEqual([1])
  await act(() => player.dispatch({ type: 'startSimilar', name: '', picks: [{ trackId: 100 }] }))
  await settle()
  await act(() => player.dispatch({ type: 'remove', keys: [player.working.peek().rows[0]!.key] }))
  await act(() => player.dispatch({ type: 'remove', keys: [player.working.peek().rows[0]!.key] }))
  await settle()
  expect(pane()).toHaveTextContent('No other song fits, so nothing follows.')
})

test('while the answer takes long it says so, and asks only once', async () => {
  const user = await show()
  let give!: (reply: Reply) => void
  next = () => new Promise((resolve) => (give = resolve))
  await choose(user, 'Add similar songs')
  expect(pane()).not.toHaveTextContent('Looking for similar songs')
  expect(await items(user)).toEqual([['Add similar songs', true], ['Keep playing similar songs', true]])
  expect(await within(pane()).findByText('Looking for similar songs…')).toBeInTheDocument()
  give({ body: { trackIds: [100], reasons: {}, artists } })
  await settle()
  await settle()
  expect(pane()).not.toHaveTextContent('Looking for similar songs')
  expect(ids()).toEqual([1, 2, 3, 100])
})

test('Why this song? opens a sheet with a sentence for each reason, and names stay text', async () => {
  const user = await show()
  await choose(user, 'Add similar songs')
  await user.click(button('Actions for Song 1'))
  expect(screen.queryByRole('menuitem', { name: 'Why this song?' })).not.toBeInTheDocument()
  await user.keyboard('{Escape}')
  await choose(user, 'Why this song?', 'Actions for Song 100')

  const sheet = () => screen.queryByRole('dialog', { name: 'Why this song?' })
  expect(within(sheet()!).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'Listeners of <b>Band one</b> also play Alex.',
    'From the same years.',
  ])
  expect(sheet()).toHaveTextContent('Song 100')
  expect(within(sheet()!).getByRole('button', { name: 'Close' })).toHaveFocus()
  await user.tab()
  expect(within(sheet()!).getByRole('button', { name: 'Close' })).toHaveFocus()
  // Escape closes the sheet and leaves the selection.
  await user.keyboard('{Escape}')
  expect(sheet()).not.toBeInTheDocument()
  expect(button('Actions for Song 100')).toHaveFocus()
  expect(pane()).toHaveTextContent('15 selected')

  await choose(user, 'Why this song?', 'Actions for Song 100')
  await user.click(sheet()!)
  expect(sheet()).toBeInTheDocument()
  await user.click(screen.getByTestId('why-behind'))
  expect(sheet()).not.toBeInTheDocument()
})

const line = () => screen.queryByRole('note')

test('with similar artists off, a line says where to turn them on, until it is closed for good', async () => {
  const user = await show()
  expect(line()).not.toBeInTheDocument()
  await choose(user, 'Add similar songs')
  expect(line()).toHaveTextContent('“Use similar artists from ListenBrainz”')
  await user.click(within(line()!).getByRole('button', { name: 'Settings' }))
  expect(settingsOpen.value).toBe(true)
  await user.click(within(line()!).getByRole('button', { name: 'Do not show this again' }))
  expect(line()).not.toBeInTheDocument()
  expect(window.localStorage.getItem('fig.similarArtistsLineClosed')).toBe('true')
  await choose(user, 'Add similar songs')
  expect(line()).not.toBeInTheDocument()
})

test.each(['on', 'looking', 'disabled'])('with similar artists %s there is no such line', async (state) => {
  artists = state
  const user = await show()
  await choose(user, 'Add similar songs')
  expect(ids()).toHaveLength(18)
  expect(line()).not.toBeInTheDocument()
})
