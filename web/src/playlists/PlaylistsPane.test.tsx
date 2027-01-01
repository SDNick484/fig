import { act, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { App } from '../App'
import { showPane, visiblePane } from '../layout/panes'
import { commands, type PlayerCommands } from '../player/commands'
import { sidebarTabs } from '../sidebar/registry'
import { dismissToast, Toaster } from '../ui/Toast'
import { PlaylistsPane, reloadPlaylists } from './PlaylistsPane'
import { fakeServer, held } from './testServer'

const LIST = {
  playlists: [
    { id: 1, name: 'Favorites', kind: 'smart', revision: 1, trackCount: 0 },
    { id: 2, name: 'Road trip', kind: 'static', revision: 7, trackCount: 3 },
    { id: 3, name: 'Quiet', kind: 'static', revision: 1, trackCount: 1 },
  ],
}

const mock = <K extends keyof PlayerCommands>() => vi.fn<NonNullable<PlayerCommands[K]>>()
const player = {
  append: mock<'append'>(),
  playNext: mock<'playNext'>(),
  queue: mock<'queue'>(),
  playNow: mock<'playNow'>(),
  replace: mock<'replace'>(),
  seek: mock<'seek'>(),
  togglePlay: mock<'togglePlay'>(),
}

function server(extra: Parameters<typeof fakeServer>[0] = {}) {
  return fakeServer({
    'GET /api/playlists': () => ({ body: LIST }),
    'GET /api/playlists/2': () => ({
      body: { id: 2, name: 'Road trip', kind: 'static', revision: 8, trackIds: [5, 6, 5] },
    }),
    'GET /api/playlists/3': () => ({
      body: { id: 3, name: 'Quiet', kind: 'static', revision: 1, trackIds: [9] },
    }),
    'GET /api/smart/1/tracks': () => ({ body: { trackIds: [4, 2] } }),
    ...extra,
  })
}

async function show() {
  const user = userEvent.setup()
  render(
    <>
      <PlaylistsPane />
      <Toaster />
    </>,
  )
  await screen.findByRole('button', { name: /^Road trip/ })
  return user
}

async function choose(user: ReturnType<typeof userEvent.setup>, name: string, item: string) {
  await user.click(screen.getByRole('button', { name: `Actions for ${name}` }))
  await user.click(screen.getByRole('menuitem', { name: item }))
}

const group = (name: string) => screen.getByRole('region', { name })
let real: PlayerCommands
// The list outlives the pane, so each test has a profile of its own.
let profile = 100

beforeEach(() => {
  real = commands.current
  commands.current = { ...player }
  profileId.value = ++profile
})

afterEach(() => {
  commands.current = real
  profileId.value = null
  visiblePane.value = 'context'
  dismissToast()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test('is the third sidebar tab', () => {
  expect(sidebarTabs().find((tab) => tab.id === 'playlists')).toMatchObject({
    label: 'Playlists',
    order: 30,
  })
})

test('shows smart and saved playlists in two groups', async () => {
  server()
  await show()
  expect(within(group('Smart playlists')).getByRole('button', { name: 'Favorites' })).toBeInTheDocument()
  const saved = group('Saved playlists')
  expect(within(saved).getByRole('button', { name: /^Road trip 3 tracks$/ })).toBeInTheDocument()
  expect(within(saved).getByRole('button', { name: /^Quiet 1 track$/ })).toBeInTheDocument()
})

test('says how to make one when there is no saved playlist', async () => {
  server({ 'GET /api/playlists': () => ({ body: { playlists: [] } }) })
  render(<PlaylistsPane />)
  expect(await screen.findByText(/Save as/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'New smart playlist' })).toBeInTheDocument()
})

test('shows loading only after a while, and an error with Retry', async () => {
  vi.useFakeTimers()
  const first = held()
  const fake = server({ 'GET /api/playlists': first.handler })
  render(<PlaylistsPane />)
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(250)
  })
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  first.give({ status: 500, body: { error: { code: 'broken', message: 'It broke' } } })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
  expect(screen.getByRole('alert')).toHaveTextContent('The playlists could not be loaded. It broke')
  vi.useRealTimers()
  fake.routes['GET /api/playlists'] = () => ({ body: LIST })
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('button', { name: 'Favorites' })).toBeInTheDocument()
})

test('reloads on demand, and only the latest answer is shown', async () => {
  const fake = server()
  await show()
  const slow = held()
  fake.routes['GET /api/playlists'] = slow.handler
  const old = reloadPlaylists()
  fake.routes['GET /api/playlists'] = () => ({
    body: { playlists: [{ id: 4, name: 'Newest', kind: 'static', revision: 1, trackCount: 2 }] },
  })
  await act(() => reloadPlaylists())
  slow.give({ body: LIST })
  await act(() => old)
  expect(screen.getByRole('button', { name: /^Newest/ })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Road trip/ })).not.toBeInTheDocument()
})

test('reloads for another profile, showing nothing of the old one meanwhile', async () => {
  const fake = server()
  await show()
  const slow = held()
  fake.routes['GET /api/playlists'] = slow.handler
  await act(() => void (profileId.value = ++profile))
  expect(screen.queryByRole('button', { name: /^Road trip/ })).not.toBeInTheDocument()
  slow.give({ body: { playlists: [] } })
  expect(await screen.findByText(/Save as/)).toBeInTheDocument()
})

test('opening a saved playlist replaces the working one, with where it came from', async () => {
  server()
  const user = await show()
  await user.click(screen.getByRole('button', { name: /^Road trip/ }))
  await screen.findByText('Opened Road trip')
  expect(player.replace).toHaveBeenCalledExactlyOnceWith([5, 6, 5], {
    playlistId: 2,
    name: 'Road trip',
    revision: 8,
  })
  expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
})

test('the message offers Undo when the player can', async () => {
  server()
  const undo = vi.fn()
  commands.current.undo = undo
  const user = await show()
  await user.click(screen.getByRole('button', { name: /^Road trip/ }))
  await user.click(await screen.findByRole('button', { name: 'Undo' }))
  expect(undo).toHaveBeenCalledOnce()
})

test('opening a smart playlist gives its matches without a source', async () => {
  server()
  const user = await show()
  await user.click(screen.getByRole('button', { name: 'Favorites' }))
  await screen.findByText('Opened Favorites')
  expect(player.replace.mock.calls).toEqual([[[4, 2]]])
})

test('a smart playlist without matches leaves the working playlist alone', async () => {
  server({ 'GET /api/smart/1/tracks': () => ({ body: { trackIds: [] } }) })
  const user = await show()
  await user.click(screen.getByRole('button', { name: 'Favorites' }))
  await screen.findByText('No tracks match Favorites')
  expect(player.replace).not.toHaveBeenCalled()
})

test('the last one tapped wins', async () => {
  const slow = held()
  server({ 'GET /api/playlists/2': slow.handler })
  const user = await show()
  await user.click(screen.getByRole('button', { name: /^Road trip/ }))
  await user.click(screen.getByRole('button', { name: /^Quiet/ }))
  await screen.findByText('Opened Quiet')
  slow.give({ body: { id: 2, name: 'Road trip', kind: 'static', revision: 8, trackIds: [5] } })
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
  expect(player.replace).toHaveBeenCalledOnce()
  expect(screen.getByRole('status')).toHaveTextContent('Opened Quiet')
})

test('an answer for the profile before is dropped', async () => {
  const slow = held()
  server({ 'GET /api/playlists/2': slow.handler })
  const user = await show()
  await user.click(screen.getByRole('button', { name: /^Road trip/ }))
  await act(() => void (profileId.value = ++profile))
  slow.give({ body: { id: 2, name: 'Road trip', kind: 'static', revision: 8, trackIds: [5] } })
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
  expect(player.replace).not.toHaveBeenCalled()
})

test('a playlist that cannot be opened says so, with Retry', async () => {
  const fake = server({
    'GET /api/playlists/2': () => ({
      status: 404,
      body: { error: { code: 'not_found', message: 'No such playlist' } },
    }),
  })
  const user = await show()
  await user.click(screen.getByRole('button', { name: /^Road trip/ }))
  await screen.findByText('Road trip could not be opened. No such playlist')
  await user.click(screen.getByRole('button', { name: 'Retry' }))
  expect(fake.sent('GET /api/playlists/2')).toHaveLength(2)
})

test.each([
  ['Append', 'append', 'Appended Road trip'],
  ['Play next', 'playNext', 'Playing next: Road trip'],
  ['Queue', 'queue', 'Queued Road trip'],
] as const)('%s in the menu', async (item, command, message) => {
  server()
  const user = await show()
  await choose(user, 'Road trip', item)
  await screen.findByText(message)
  expect(player[command]).toHaveBeenCalledExactlyOnceWith([5, 6, 5])
  expect(player.replace).not.toHaveBeenCalled()
})

test('only smart playlists offer Play endlessly and Edit rules', async () => {
  server()
  const user = await show()
  const items = () => screen.getAllByRole('menuitem').map((item) => item.textContent)
  await user.click(screen.getByRole('button', { name: 'Actions for Road trip' }))
  const both = ['Append', 'Play next', 'Queue', 'Move up', 'Move down', 'Rename', 'Delete']
  expect(items()).toEqual(both)
  await user.keyboard('{Escape}')
  await user.click(screen.getByRole('button', { name: 'Actions for Favorites' }))
  expect(items()).toEqual(['Play endlessly', ...both, 'Edit rules'])
})

describe('Play endlessly', () => {
  const unlock = vi.fn()
  const playEndlessly = vi.fn()
  const goBack = vi.fn()
  beforeEach(() => {
    commands.current = { ...player, unlock, playEndlessly, goBack }
  })
  const PATH = 'POST /api/smart/1/next'

  test('asks for the song to start with and 15 more, and unlocks the audio within the tap', async () => {
    const slow = held()
    const fake = server({ [PATH]: slow.handler })
    const user = await show()
    await choose(user, 'Favorites', 'Play endlessly')
    expect(fake.sent(PATH)).toMatchObject([{ body: { count: 16, upcoming: [], recent: [] } }])
    expect(unlock).toHaveBeenCalledOnce()
    expect(playEndlessly).not.toHaveBeenCalled()
    slow.give({ body: { trackIds: [4, 2] } })
    await screen.findByText('Playing Favorites endlessly')
    expect(playEndlessly).toHaveBeenCalledExactlyOnceWith(1, 'Favorites', [4, 2])
    expect(player.replace).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Go back' }))
    expect(goBack).toHaveBeenCalledOnce()
  })

  test('without a match nothing is replaced', async () => {
    server({ [PATH]: () => ({ body: { trackIds: [] } }) })
    const user = await show()
    await choose(user, 'Favorites', 'Play endlessly')
    await screen.findByText('No tracks match Favorites')
    expect(playEndlessly).not.toHaveBeenCalled()
  })

  test('is dropped when another playlist is opened meanwhile', async () => {
    const slow = held()
    server({ [PATH]: slow.handler })
    const user = await show()
    await choose(user, 'Favorites', 'Play endlessly')
    await user.click(screen.getByRole('button', { name: /^Quiet/ }))
    await screen.findByText('Opened Quiet')
    slow.give({ body: { trackIds: [4] } })
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
    expect(playEndlessly).not.toHaveBeenCalled()
  })

  test('says when it did not work, with Retry', async () => {
    const error = { code: 'http_error', message: 'Try later' }
    const fake = server({ [PATH]: () => ({ status: 500, body: { error } }) })
    const user = await show()
    await choose(user, 'Favorites', 'Play endlessly')
    await screen.findByText('Favorites could not be played endlessly. Try later')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(fake.sent(PATH)).toHaveLength(2)
    expect(unlock).toHaveBeenCalledTimes(2)
  })
})

test('Rename sends the new name and puts the focus back', async () => {
  const fake = server({ 'PATCH /api/playlists/2': () => ({ status: 204 }) })
  const user = await show()
  await choose(user, 'Road trip', 'Rename')
  const name = screen.getByRole('textbox', { name: 'New name for Road trip' })
  expect(name).toHaveFocus()
  expect(name).toHaveValue('Road trip')
  await user.clear(name)
  fake.routes['GET /api/playlists'] = () => ({
    body: { playlists: [{ id: 2, name: 'Long drive', kind: 'static', revision: 7, trackCount: 3 }] },
  })
  await user.type(name, '  Long drive {Enter}')
  expect(await screen.findByRole('button', { name: 'Actions for Long drive' })).toHaveFocus()
  expect(fake.sent('PATCH /api/playlists/2')[0]!.body).toEqual({ name: 'Long drive' })
})

test('Rename can be left, and a failure is shown beside the name', async () => {
  const fake = server({
    'PATCH /api/playlists/2': () => ({
      status: 500,
      body: { error: { code: 'broken', message: 'It broke' } },
    }),
  })
  const user = await show()
  await choose(user, 'Road trip', 'Rename')
  await user.keyboard('x{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('It broke')
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Actions for Road trip' })).toHaveFocus()
  expect(fake.sent('PATCH /api/playlists/2')).toHaveLength(1)
})

test('Delete asks first', async () => {
  const fake = server({ 'DELETE /api/playlists/2': () => ({ status: 204 }) })
  const user = await show()
  await choose(user, 'Road trip', 'Delete')
  expect(screen.getByText('Delete Road trip?')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(fake.sent('DELETE /api/playlists/2')).toHaveLength(0)
  expect(screen.getByRole('button', { name: 'Actions for Road trip' })).toHaveFocus()

  await choose(user, 'Road trip', 'Delete')
  fake.routes['GET /api/playlists'] = () => ({ body: { playlists: [LIST.playlists[2]] } })
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await screen.findByText('Deleted Road trip')
  expect(screen.queryByRole('button', { name: /^Road trip/ })).not.toBeInTheDocument()
  expect(fake.sent('DELETE /api/playlists/2')).toHaveLength(1)
})

test('on the phone it is opened by showPane, which the Collection header uses', async () => {
  server()
  window.innerWidth = 390
  render(<App />)
  await act(() => void showPane('playlists'))
  expect(await screen.findByRole('button', { name: 'Favorites' })).toBeVisible()
  await userEvent.click(screen.getByRole('tab', { name: 'Collection' }))
  expect(visiblePane.value).toBe('collection')
  window.innerWidth = 1024
})

const ORDER = {
  playlists: [
    { id: 2, name: 'Road trip', kind: 'static', revision: 7, trackCount: 3 },
    { id: 1, name: 'Favorites', kind: 'smart', revision: 1, trackCount: 0 },
    { id: 3, name: 'Quiet', kind: 'static', revision: 1, trackCount: 1 },
    { id: 4, name: 'Loud', kind: 'static', revision: 1, trackCount: 1 },
  ],
}

const saved = () =>
  within(group('Saved playlists'))
    .getAllByRole('listitem')
    .map((row) => row.querySelector('.fig-playlists-open > span')!.textContent)

test('a playlist moves up and down past its neighbor of the same kind', async () => {
  const [road, favorites, quiet, loud] = ORDER.playlists
  let list = ORDER.playlists
  const fake = server({
    'GET /api/playlists': () => ({ body: { playlists: list } }),
    'PATCH /api/playlists/3': () => {
      list = [quiet!, road!, favorites!, loud!]
      return { status: 204 }
    },
  })
  const user = await show()
  await choose(user, 'Quiet', 'Move up')
  expect(saved()).toEqual(['Quiet', 'Road trip', 'Loud'])
  // The position counts smart playlists too.
  expect(fake.sent('PATCH /api/playlists/3').map((call) => call.body)).toEqual([{ position: 0 }])
  expect(screen.getByRole('button', { name: 'Actions for Quiet' })).toHaveFocus()
})

test('the first cannot move up, nor the last down', async () => {
  server({ 'GET /api/playlists': () => ({ body: ORDER }) })
  const user = await show()
  await user.click(screen.getByRole('button', { name: 'Actions for Road trip' }))
  expect(screen.getByRole('menuitem', { name: 'Move up' })).toBeDisabled()
  expect(screen.getByRole('menuitem', { name: 'Move down' })).toBeEnabled()
  await user.keyboard('{Escape}')
  await user.click(screen.getByRole('button', { name: 'Actions for Loud' }))
  expect(screen.getByRole('menuitem', { name: 'Move down' })).toBeDisabled()
  await user.keyboard('{Escape}')
  await user.click(screen.getByRole('button', { name: 'Actions for Favorites' }))
  expect(screen.getByRole('menuitem', { name: 'Move up' })).toBeDisabled()
  expect(screen.getByRole('menuitem', { name: 'Move down' })).toBeDisabled()
})

test('two quick moves are sent one after the other, and both show at once', async () => {
  const first = held()
  const after = [ORDER.playlists[1]!, ORDER.playlists[2]!, ORDER.playlists[3]!, ORDER.playlists[0]!]
  let list = ORDER.playlists
  const fake = server({
    'GET /api/playlists': () => ({ body: { playlists: list } }),
    'PATCH /api/playlists/2': first.handler,
  })
  const user = await show()
  await choose(user, 'Road trip', 'Move down')
  fake.routes['PATCH /api/playlists/2'] = () => ({ status: 204 })
  await choose(user, 'Road trip', 'Move down')
  expect(saved()).toEqual(['Quiet', 'Loud', 'Road trip'])
  expect(fake.sent('PATCH /api/playlists/2')).toHaveLength(1)
  // A list asked for meanwhile waits for the moves, and does not undo them.
  const reload = reloadPlaylists()
  expect(fake.sent('GET /api/playlists')).toHaveLength(1)
  list = after
  await act(async () => {
    first.give({ status: 204 })
    await reload
  })
  expect(fake.sent('PATCH /api/playlists/2').map((call) => call.body)).toEqual([
    { position: 2 },
    { position: 3 },
  ])
  expect(saved()).toEqual(['Quiet', 'Loud', 'Road trip'])
})

test('a move that fails puts the list back and says so, and drops what followed', async () => {
  const first = held()
  const fake = server({
    'GET /api/playlists': () => ({ body: ORDER }),
    'PATCH /api/playlists/2': first.handler,
  })
  const user = await show()
  await choose(user, 'Road trip', 'Move down')
  await choose(user, 'Road trip', 'Move down')
  await act(async () => {
    first.give({ status: 500, body: { error: { code: 'x', message: 'The disk is full' } } })
    await reloadPlaylists()
  })
  expect(saved()).toEqual(['Road trip', 'Quiet', 'Loud'])
  expect(screen.getByText('Road trip could not be moved. The disk is full')).toBeInTheDocument()
  expect(fake.sent('PATCH /api/playlists/2')).toHaveLength(1)
})
