import { act, fireEvent, render, screen } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { visiblePane } from '../../layout/panes'
import { nowPlaying } from '../../player/commands'
import { clearAnswers } from '../answers'
import { contextTabs } from '../registry'
import { later, pass, serve } from '../testHelpers'
import { wikiAbout, WikiTab } from './WikiTab'

const found = (title: string, more: object = {}) => ({
  status: 'found',
  title,
  extract: `About ${title}.\nA second paragraph.`,
  url: 'https://en.wikipedia.org/wiki/Example',
  thumbnailUrl: '/api/covers/1?size=300',
  source: 'wikipedia',
  ...more,
})

// Tracks 1 and 2 are by one band, track 3 by another.
const TRACKS: Record<string, { title: string; artist: string; album: string }> = {
  '1': { title: 'One', artist: 'The Examples', album: 'First' },
  '2': { title: 'Two', artist: 'The Examples', album: 'Second' },
  '3': { title: 'Three', artist: 'Other Band', album: 'Third' },
}

function server(wiki: (trackId: string, about: string) => unknown) {
  return serve((path) => {
    const url = new URL(path, 'http://example.com')
    const id = url.searchParams.get('ids')
    if (id !== null) return { tracks: [{ ...TRACKS[id], albumArtist: '' }] }
    return wiki(url.pathname.split('/').pop()!, url.searchParams.get('about')!)
  })
}

const asked = (fetch: ReturnType<typeof server>) =>
  fetch.mock.calls.map(([path]) => path).filter((path) => path.startsWith('/api/wiki/'))
const play = async (trackId: number) => {
  void act(() => void (nowPlaying.value = { trackId, positionMs: 0, playing: true }))
  await pass()
}
const choose = async (name: string) => {
  fireEvent.click(screen.getByRole('tab', { name }))
  await pass()
}

async function show(wiki: Parameters<typeof server>[0], trackId = 1) {
  const fetch = server(wiki)
  nowPlaying.value = { trackId, positionMs: 0, playing: true }
  render(<WikiTab />)
  await pass()
  return fetch
}

beforeEach(() => {
  vi.useFakeTimers()
  clearAnswers()
  nowPlaying.value = null
  visiblePane.value = 'context'
  wikiAbout.value = 'artist'
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('is the third context tab', () => {
  expect(contextTabs().find((tab) => tab.id === 'wiki')).toMatchObject({ label: 'Wiki', order: 30 })
})

test('has Artist, Album, and Title, and loads each when it is opened', async () => {
  const fetch = await show((_, about) => found(about))
  expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
    'Artist',
    'Album',
    'Title',
  ])
  expect(asked(fetch)).toEqual(['/api/wiki/1?about=artist'])
  await choose('Album')
  await choose('Title')
  await choose('Artist')
  expect(asked(fetch)).toEqual([
    '/api/wiki/1?about=artist',
    '/api/wiki/1?about=album',
    '/api/wiki/1?about=title',
  ])
})

test('keeps the chosen sub-tab between songs and visits', async () => {
  const fetch = await show((id, about) => found(`${about} ${id}`))
  await choose('Album')
  await play(3)
  expect(asked(fetch).at(-1)).toBe('/api/wiki/3?about=album')
  expect(wikiAbout.value).toBe('album')
})

test('shows the article as paragraphs of text, with thumbnail and attribution', async () => {
  await show(() => found('The <Examples>'))
  expect(screen.getByRole('heading', { name: 'The <Examples>' })).toBeInTheDocument()
  expect(screen.getByText('About The <Examples>.').tagName).toBe('P')
  expect(screen.getByText('A second paragraph.').tagName).toBe('P')
  expect(document.querySelector('img')).toHaveAttribute('src', '/api/covers/1?size=300')
  const credit = screen.getByText(/From Wikipedia/)
  expect(credit).toHaveTextContent('From Wikipedia, "The <Examples>", licensed under CC BY-SA 4.0.')
  for (const [name, href] of [
    ['The <Examples>', 'https://en.wikipedia.org/wiki/Example'],
    ['CC BY-SA 4.0', 'https://creativecommons.org/licenses/by-sa/4.0/'],
  ]) {
    const link = screen.getByRole('link', { name })
    expect(link).toHaveAttribute('href', href)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  }
})

test.each(['javascript:alert(1)', 'http://example.com/a', ''])(
  'makes no link of the address %j',
  async (url) => {
    await show(() => found('Band', { url }))
    expect(screen.queryByRole('link', { name: 'Band' })).not.toBeInTheDocument()
    expect(screen.getByText(/From Wikipedia/)).toHaveTextContent('"Band"')
  },
)

test.each([null, 'https://upload.example.com/a.jpg', '//example.com/a.jpg'])(
  'takes a thumbnail from this server only, not %j',
  async (thumbnailUrl) => {
    await show(() => found('Band', { thumbnailUrl }))
    expect(document.querySelector('img')).toBeNull()
  },
)

test.each([
  ['Artist', 'artist'],
  ['Album', 'album'],
  ['Title', 'song'],
])('says that there is no article under %s', async (tab, what) => {
  await show(() => ({ status: 'none' }))
  await choose(tab)
  expect(screen.getByText(`No article found for this ${what}.`)).toBeInTheDocument()
})

test('says that the service is busy, retries once, and offers Retry', async () => {
  const fetch = await show(() => ({ status: 'later' }))
  expect(screen.getByText(/service is busy/)).toBeInTheDocument()
  await pass(60_000)
  await pass(120_000)
  expect(asked(fetch)).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await pass()
  expect(asked(fetch)).toHaveLength(3)
})

test('gives a failed request a sentence and a Retry button', async () => {
  await show(() => new Response('', { status: 500 }))
  expect(screen.getByText('The article could not be loaded.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
})

test('keeps the artist page while the next song by the same artist is looked up', async () => {
  const next = later<object>()
  await show((id) => (id === '1' ? found('The Examples') : next.promise))
  await play(2)
  await pass(1_000)
  expect(screen.getByRole('heading', { name: 'The Examples' })).toBeInTheDocument()
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  next.resolve(found('New text'))
  await pass()
  expect(screen.getByRole('heading', { name: 'New text' })).toBeInTheDocument()
})

test('drops the old text for another artist, and for another album', async () => {
  await show((id, about) => (id === '1' ? found(about) : new Promise(() => {})))
  await play(3)
  await pass(250)
  expect(screen.queryByRole('heading', { name: 'artist' })).not.toBeInTheDocument()
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  await play(1)
  await choose('Album')
  expect(screen.getByRole('heading', { name: 'album' })).toBeInTheDocument()
  await play(2)
  expect(screen.queryByRole('heading', { name: 'album' })).not.toBeInTheDocument()
})

test('a late answer for the song before does not change the screen', async () => {
  const first = later<object>()
  await show((id) => (id === '1' ? first.promise : found('Right')), 1)
  await play(3)
  first.resolve(found('Wrong'))
  await pass()
  expect(screen.getByRole('heading', { name: 'Right' })).toBeInTheDocument()
})

test('asks for nothing while nothing is playing or the tab is not shown', async () => {
  const fetch = server(() => found('x'))
  render(<WikiTab />)
  await pass()
  expect(screen.getByText('Nothing is playing.')).toBeInTheDocument()
  void act(() => void (visiblePane.value = 'collection'))
  await play(1)
  expect(fetch).not.toHaveBeenCalled()
})
