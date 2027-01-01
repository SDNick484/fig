import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../../api/client'
import { libraryChanged } from '../../collection/store'
import { commands, nowPlaying, type PlayerCommands } from '../../player/commands'
import { Toaster } from '../../ui/Toast'
import { contextTabs } from '../registry'
import { MusicTab } from './MusicTab'
import { statsChanged } from './refresh'
import { album, deferred, json, mockFetch, stats, track } from './testData'

const before: PlayerCommands = commands.current
const noon = (daysAgo: number) => {
  const date = new Date()
  date.setHours(12, 0, 0, 0)
  date.setDate(date.getDate() - daysAgo)
  return Math.floor(date.getTime() / 1000)
}

const played = track(1, {
  stats: stats({
    playCount: 41,
    score: 87.6,
    rating: 8,
    firstPlayed: noon(400),
    lastPlayed: noon(1),
  }),
})

function routes(extra: Record<string, unknown> = {}) {
  return {
    '/api/context/home': { recent: [], newest: [], favorites: [] },
    '/api/tracks?ids=1': { tracks: [played] },
    '/api/context/1': { favorites: [played], albums: [album(20, { album: 'Second Record' })] },
    '/api/tracks?ids=2': { tracks: [track(2)] },
    '/api/context/2': { favorites: [], albums: [] },
    ...extra,
  }
}

const play = (trackId: number | null, positionMs = 0) =>
  act(() => {
    nowPlaying.value = trackId === null ? null : { trackId, positionMs, playing: true }
  })

const box = (name: string | RegExp) => screen.findByRole('region', { name })

beforeEach(() => {
  profileId.value = 1
  nowPlaying.value = null
})
afterEach(() => {
  commands.current = before
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test('is the first context tab', () => {
  expect(contextTabs()[0]).toMatchObject({ id: 'music', label: 'Music', order: 10 })
})

test('shows the playing track with its statistics and dates', async () => {
  mockFetch(routes())
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const now = await box('Now playing')
  for (const text of ['Song 1', 'The Examples', 'First Record', '2001', 'Played 41 times']) {
    expect(within(now).getByText(text)).toBeInTheDocument()
  }
  expect(within(now).getByText('88')).toBeInTheDocument()
  expect(within(now).getByRole('slider', { name: 'Rating' })).toHaveAttribute('aria-valuenow', '8')
  const last = within(now).getByText('yesterday')
  expect(last).toHaveAttribute('title', expect.stringContaining('12:00'))
  const first = new Date(noon(400) * 1000)
  expect(
    within(now).getByText(new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(first)),
  ).toHaveAttribute('datetime', first.toISOString())
})

test('a track never played says so, and empty boxes are hidden', async () => {
  mockFetch(routes())
  nowPlaying.value = { trackId: 2, positionMs: 0, playing: true }
  render(<MusicTab />)
  const now = await box('Now playing')
  expect(within(now).getByText('Not played yet')).toBeInTheDocument()
  expect(within(now).queryByText('Score')).not.toBeInTheDocument()
  expect(within(now).queryByText('Last played')).not.toBeInTheDocument()
  expect(screen.getAllByRole('region')).toHaveLength(1)
})

test('the rating changes at once, and goes back when the server refuses', async () => {
  const answer = deferred()
  mockFetch(routes({ '/api/tracks/1/rating': () => answer.promise }))
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const slider = within(await box('Now playing')).getByRole('slider', { name: 'Rating' })
  fireEvent.keyDown(slider, { key: 'End' })
  expect(slider).toHaveAttribute('aria-valuenow', '10')
  await act(async () => {
    answer.resolve({ error: { code: 'x', message: 'No' } }, 500)
    await answer.promise
  })
  await waitFor(() => expect(slider).toHaveAttribute('aria-valuenow', '8'))
})

test('the cover opens large, and closes with Escape or a tap', async () => {
  mockFetch(routes())
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const open = await screen.findByRole('button', { name: 'Show a larger cover' })
  expect(open.querySelector('img')).toHaveAttribute('src', '/api/covers/1?size=300')
  const user = userEvent.setup()
  await user.click(open)
  const dialog = screen.getByRole('dialog', { name: 'Cover' })
  expect(dialog.querySelector('img')).toHaveAttribute('src', '/api/covers/1?size=1000')
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(open).toHaveFocus()
  await user.click(open)
  await user.click(screen.getByRole('dialog'))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('a cover that cannot be loaded leaves an empty square', async () => {
  mockFetch(routes())
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const open = await screen.findByRole('button', { name: 'Show a larger cover' })
  fireEvent.error(open.querySelector('img')!)
  expect(screen.queryByRole('button', { name: 'Show a larger cover' })).not.toBeInTheDocument()
})

test('favorite tracks have a plus button and the collection menu', async () => {
  mockFetch(routes())
  const append = vi.fn<(ids: number[]) => void>()
  const playNext = vi.fn<(ids: number[]) => void>()
  const queue = vi.fn<(ids: number[]) => void>()
  const playNow = vi.fn<(ids: number[]) => void>()
  const replace = vi.fn<(ids: number[]) => void>()
  commands.current = { ...before, append, playNext, queue, playNow, replace }
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(
    <>
      <MusicTab />
      <Toaster />
    </>,
  )
  const favorites = await box('Favorite tracks by The Examples')
  const user = userEvent.setup()
  await user.click(within(favorites).getByRole('button', { name: 'Append Song 1' }))
  expect(append).toHaveBeenLastCalledWith([1])
  for (const [label, command] of [
    ['Append', append],
    ['Play next', playNext],
    ['Queue', queue],
    ['Play now', playNow],
    ['Replace playlist', replace],
  ] as const) {
    await user.click(within(favorites).getByRole('button', { name: 'Actions for Song 1' }))
    await user.click(screen.getByRole('menuitem', { name: label }))
    expect(command).toHaveBeenLastCalledWith([1])
    if (command === playNext) expect(screen.getByRole('status')).toHaveTextContent('Playing next: 1 track')
  }
  await user.dblClick(within(favorites).getByText('Song 1'))
  expect(append).toHaveBeenCalledTimes(3)
})

test('an album expands to its tracks, and is appended whole', async () => {
  const fetch = mockFetch(
    routes({ '/api/albums/20/tracks': { tracks: [track(20), track(21, { artist: 'Guest' })] } }),
  )
  const append = vi.fn<(ids: number[]) => void>()
  commands.current = { ...before, append }
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const albums = await box('Other albums by The Examples')
  const user = userEvent.setup()
  await user.click(within(albums).getByRole('button', { name: 'Append Second Record' }))
  await waitFor(() => expect(append).toHaveBeenLastCalledWith([20, 21]))
  const toggle = within(albums).getByRole('button', { name: /^Second Record/ })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await user.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(await within(albums).findByText('Song 21')).toBeInTheDocument()
  expect(within(albums).getByText('Guest')).toBeInTheDocument()
  await user.click(within(albums).getByRole('button', { name: 'Append Song 21' }))
  expect(append).toHaveBeenLastCalledWith([21])
  await user.click(toggle)
  expect(within(albums).queryByText('Song 21')).not.toBeInTheDocument()
  // The plus button, the first press on the row (for a drag), and the opening.
  expect(fetch.mock.calls.filter(([url]) => url === '/api/albums/20/tracks')).toHaveLength(3)
})

test('changing track quickly shows only the last one', async () => {
  const slow = deferred()
  mockFetch(routes({ '/api/tracks?ids=1': () => slow.promise }))
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  void play(2)
  expect(await screen.findByText('Song 2')).toBeInTheDocument()
  await act(async () => {
    slow.resolve({ tracks: [played] })
    await slow.promise
  })
  expect(screen.queryByText('Song 1')).not.toBeInTheDocument()
  expect(screen.getByText('Song 2')).toBeInTheDocument()
})

test('fetches again for a new track and a counted play, not for the position', async () => {
  let count = 41
  const fetch = mockFetch(
    routes({
      '/api/tracks?ids=1': () =>
        json({ tracks: [track(1, { stats: stats({ playCount: count }) })] }),
      '/api/context/1': { favorites: [], albums: [] },
    }),
  )
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  await screen.findByText('Played 41 times')
  void play(1, 5000)
  expect(fetch).toHaveBeenCalledTimes(2)
  count = 42
  void act(() => void statsChanged.value++)
  expect(await screen.findByText('Played 42 times')).toBeInTheDocument()
  expect(fetch).toHaveBeenCalledTimes(4)
  void play(2)
  await screen.findByText('Song 2')
  expect(fetch).toHaveBeenCalledTimes(6)
})

test('says Loading only after 200 ms, and an error has a Retry button', async () => {
  vi.useFakeTimers()
  const first = deferred()
  let answer: () => Response | Promise<Response> = () => first.promise
  mockFetch(routes({ '/api/context/home': () => answer() }))
  render(<MusicTab />)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(199)
  })
  expect(screen.queryByText('Loading')).not.toBeInTheDocument()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1)
  })
  expect(screen.getByText('Loading')).toBeInTheDocument()
  await act(async () => {
    first.resolve({ error: { code: 'x', message: 'The library is busy' } }, 500)
    await vi.advanceTimersByTimeAsync(0)
  })
  expect(screen.queryByText('Loading')).not.toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('The library is busy')
  vi.useRealTimers()
  answer = () => json({ recent: [track(3)], newest: [], favorites: [] })
  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Song 3')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('home appears when nothing is playing', async () => {
  mockFetch(
    routes({
      '/api/context/home': {
        recent: [track(3)],
        newest: [album(30)],
        favorites: [album(40, { albumArtist: 'Another Band' })],
      },
    }),
  )
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  await box('Now playing')
  void play(null)
  expect(within(await box('Recently played')).getByText('Song 3')).toBeInTheDocument()
  expect(within(await box('Newest albums')).getByText('Record 30')).toBeInTheDocument()
  expect(within(await box('Favorite albums')).getByText(/Another Band/)).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Now playing' })).not.toBeInTheDocument()
})

test('home is fetched again when a scan has changed the library', async () => {
  let newest = [] as ReturnType<typeof album>[]
  mockFetch(routes({ '/api/context/home': () => json({ recent: [], newest, favorites: [] }) }))
  render(<MusicTab />)
  await screen.findByText(/Nothing to show yet/)
  newest = [album(20, { album: 'Just Added' })]
  void act(() => void libraryChanged.value++)
  expect(await screen.findByText('Just Added')).toBeInTheDocument()
  expect(screen.queryByText(/Nothing to show yet/)).not.toBeInTheDocument()
})

test('an empty home says why it is empty', async () => {
  mockFetch(routes())
  render(<MusicTab />)
  expect(await screen.findByText(/Nothing to show yet/)).toBeInTheDocument()
  expect(screen.queryByRole('region')).not.toBeInTheDocument()
})

test('a compilation names the artist of the track', async () => {
  const guest = track(5, { artist: 'Jordan', albumArtist: 'Various Artists' })
  mockFetch(
    routes({
      '/api/tracks?ids=5': { tracks: [guest] },
      '/api/context/5': { favorites: [guest], albums: [] },
    }),
  )
  nowPlaying.value = { trackId: 5, positionMs: 0, playing: true }
  render(<MusicTab />)
  expect(await box('Favorite tracks by Jordan')).toBeInTheDocument()
})

const transfer = () => ({ setData: vi.fn(), effectAllowed: 'none' })
const press = (of: Element, pointerType = 'mouse') =>
  fireEvent.pointerDown(of, { pointerType, button: 0 })

test('a track is dragged to the playlist by mouse, not by finger', async () => {
  mockFetch(routes())
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const favorites = await box('Favorite tracks by The Examples')
  const name = within(favorites).getByText('Song 1').closest('[draggable="true"]')!
  const data = transfer()
  press(name, 'touch')
  expect(fireEvent.dragStart(name, { dataTransfer: data })).toBe(false)
  expect(data.setData).not.toHaveBeenCalled()
  press(name)
  expect(fireEvent.dragStart(name, { dataTransfer: data })).toBe(true)
  expect(data.setData).toHaveBeenCalledWith('application/x-fig-tracks', '[1]')
  expect(data.effectAllowed).toBe('copy')
})

test('a whole album is dragged once its tracks are there', async () => {
  const answer = deferred()
  const fetch = mockFetch(routes({ '/api/albums/20/tracks': () => answer.promise }))
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const albums = await box('Other albums by The Examples')
  const toggle = within(albums).getByRole('button', { name: /^Second Record/ })
  const data = transfer()
  press(toggle, 'touch')
  expect(fireEvent.dragStart(toggle, { dataTransfer: data })).toBe(false)
  expect(fetch.mock.calls.filter(([url]) => url === '/api/albums/20/tracks')).toHaveLength(0)
  press(toggle)
  expect(fireEvent.dragStart(toggle, { dataTransfer: data })).toBe(false)
  expect(data.setData).not.toHaveBeenCalled()
  await act(async () => {
    answer.resolve({ tracks: [track(20), track(21)] })
    await new Promise((done) => setTimeout(done, 0))
  })
  press(toggle)
  expect(fireEvent.dragStart(toggle, { dataTransfer: data })).toBe(true)
  expect(data.setData).toHaveBeenCalledWith('application/x-fig-tracks', '[20,21]')
})

test('the album row still opens from the keyboard', async () => {
  mockFetch(routes({ '/api/albums/20/tracks': { tracks: [track(20)] } }))
  nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
  render(<MusicTab />)
  const toggle = within(await box('Other albums by The Examples')).getByRole('button', {
    name: /^Second Record/,
  })
  toggle.focus()
  const user = userEvent.setup()
  await user.keyboard('{Enter}')
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await user.keyboard(' ')
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
})

test('asks the server for nothing until someone has said who is listening', async () => {
  const fetched = mockFetch(routes())
  profileId.value = null
  render(<MusicTab />)
  expect(fetched).not.toHaveBeenCalled()
  void act(() => {
    profileId.value = 1
  })
  expect(await screen.findByText(/Nothing to show yet/)).toBeInTheDocument()
})
