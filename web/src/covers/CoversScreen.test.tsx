import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { album as albumRef, json, track } from '../context/music/testData'
import { Albums } from '../context/music/Albums'
import { NowPlaying } from '../context/music/NowPlaying'
import { coversOpen } from '../layout/panes'
import { connectMediaSession } from '../player/mediaSession'
import { LibrarySection } from '../settings/LibrarySection'
import type { CoverAlbum } from './AlbumCover'
import { CoversScreen } from './CoversScreen'
import { coversChanged, coverUrl, coverVersion } from './coverVersion'

const HASH = 'a'.repeat(64)
const cover = (trackId: number, part: Partial<CoverAlbum> = {}): CoverAlbum => ({
  trackId,
  album: `Record ${trackId}`,
  albumArtist: 'The Examples',
  year: 1999,
  trackCount: 2,
  hash: null,
  source: null,
  ...part,
})

interface Call {
  method: string
  url: string
  init: RequestInit
}
type Handler = (call: Call) => Response | Promise<Response> | undefined

let albums: CoverAlbum[]
let checking: boolean
let calls: Call[]

const fail = (status: number, message = 'No') => json({ error: { code: 'x', message } }, status)

/** The server of the contract, with what `handle` answers first. */
function server(handle: Handler = () => undefined) {
  vi.stubGlobal('fetch', (url: string, init: RequestInit = {}) => {
    const call = { method: init.method ?? 'GET', url, init }
    calls.push(call)
    try {
      const own = handle(call)
      if (own) return Promise.resolve(own)
    } catch (error) {
      return Promise.reject(error as Error)
    }
    const asked = new URL(url, 'http://localhost')
    if (asked.pathname === '/api/cover-albums') {
      const missing = asked.searchParams.get('missing') === '1'
      const words = asked.searchParams.get('filter')!.toLowerCase()
      return Promise.resolve(
        json({
          checking,
          albums: albums.filter(
            (one) => (!missing || !one.hash) && one.album.toLowerCase().includes(words),
          ),
        }),
      )
    }
    const tracks = /^\/api\/albums\/(\d+)\/tracks$/.exec(asked.pathname)
    if (tracks) {
      // Track 101 is the second song of the album of track 1.
      const first = Number(tracks[1]) % 100
      const found = albums.find((one) => one.trackId === first)
      if (!found) return Promise.resolve(fail(404))
      return Promise.resolve(
        json({ tracks: [track(first, { album: found.album }), track(first + 100)] }),
      )
    }
    if (asked.pathname.endsWith('/cover-candidates')) {
      return Promise.resolve(
        json({
          status: 'ok',
          query: asked.searchParams.get('q') ?? 'Record The Examples',
          candidates: [{ id: 'abc', title: 'First Pressing', artist: 'The Examples', year: 1999 }],
        }),
      )
    }
    if (asked.pathname === '/api/cover-lookup') {
      return Promise.resolve(json({ running: false, done: 0, total: 0, found: 0 }))
    }
    return Promise.resolve(json({ hash: HASH }))
  })
}

beforeEach(() => {
  albums = [cover(1), cover(2), cover(3, { hash: HASH, source: 'folder' })]
  checking = false
  calls = []
  coversOpen.value = {}
  coverVersion.value = 0
})
afterEach(() => {
  coversOpen.value = null
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

// Twice over: what the first turn draws asks for more in effects, which need a turn of their own.
const wait = async (ms = 0) => {
  await act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
  await act(async () => void (await vi.advanceTimersByTimeAsync(0)))
}

async function open(handle?: Handler) {
  vi.useFakeTimers()
  server(handle)
  render(<CoversScreen />)
  await wait()
  await wait()
}
const click = async (name: string | RegExp) => {
  fireEvent.click(screen.getByRole('button', { name }))
  await wait()
  await wait()
}
const openAlbum = (name: string) => click(new RegExp(`^${name}`))
const asked = (method: string, start: string) =>
  calls.filter((call) => call.method === method && call.url.startsWith(start))
const pick = async (file: File) => {
  fireEvent.change(screen.getByLabelText('Image to upload'), { target: { files: [file] } })
  await wait()
  await wait()
}
const jpeg = (size = 10, type = 'image/jpeg') => {
  const file = new File(['x'], 'sleeve.jpg', { type })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

test('lists the albums without a cover, with a switch and a filter', async () => {
  await open()
  const list = screen.getByRole('list', { name: 'Albums' })
  expect(within(list).getAllByRole('listitem')).toHaveLength(2)
  expect(screen.getByText('2 albums without a cover')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show all albums' }))
  await wait()
  expect(within(screen.getByRole('list', { name: 'Albums' })).getAllByRole('listitem')).toHaveLength(3)
  expect(screen.getByText('3 albums')).toBeInTheDocument()
  fireEvent.input(screen.getByRole('searchbox', { name: 'Filter albums' }), {
    target: { value: 'record 3' },
  })
  await wait(250)
  expect(screen.getByText('1 album')).toBeInTheDocument()
  expect(asked('GET', '/api/cover-albums').at(-1)!.url).toContain('filter=record%203')
})

test('draws only the rows near the screen of 1,500 albums, with lazy pictures', async () => {
  albums = Array.from({ length: 1500 }, (_, at) => cover(at + 1, { hash: HASH }))
  await open()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show all albums' }))
  await wait()
  expect(screen.getByText('1,500 albums')).toBeInTheDocument()
  const rows = within(screen.getByRole('list', { name: 'Albums' })).getAllByRole('listitem')
  expect(rows.length).toBeLessThan(30)
  expect(rows[0]!.querySelector('img')).toHaveAttribute('loading', 'lazy')
  expect(rows[0]!.querySelector('img')).toHaveAttribute(
    'src',
    `/api/covers/by-hash/${HASH}?size=64`,
  )
})

test('says while albums are still being checked, and asks again', async () => {
  checking = true
  await open()
  expect(screen.getByText(/Still looking through the albums/)).toBeInTheDocument()
  checking = false
  albums = [cover(1)]
  await wait(3100)
  expect(screen.queryByText(/Still looking through/)).not.toBeInTheDocument()
  expect(screen.getByText('1 album without a cover')).toBeInTheDocument()
})

test('a lost network gets a message and a Retry', async () => {
  let down = true
  await open((call) => {
    if (down && call.url.startsWith('/api/cover-albums')) throw new TypeError('offline')
    return undefined
  })
  expect(screen.getByRole('alert')).toHaveTextContent('The server cannot be reached')
  down = false
  await click('Retry')
  expect(screen.getByText('2 albums without a cover')).toBeInTheDocument()
})

test('an album shows its cover, where it comes from, and the candidates', async () => {
  await open()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show all albums' }))
  await wait()
  await openAlbum('Record 3')
  expect(screen.getByRole('img', { name: 'Current cover' })).toHaveAttribute(
    'src',
    `/api/covers/by-hash/${HASH}?size=300`,
  )
  expect(screen.getByText("From the album's folder")).toBeInTheDocument()
  expect(screen.getByRole('img', { name: 'Cover of First Pressing' })).toHaveAttribute(
    'src',
    '/api/cover-candidates/abc',
  )
  expect(screen.getByRole('searchbox', { name: 'Search text' })).toHaveValue('Record The Examples')
  expect(screen.queryByRole('button', { name: 'Back to automatic' })).not.toBeInTheDocument()
})

test('the search text can be changed', async () => {
  await open()
  await openAlbum('Record 1')
  fireEvent.input(screen.getByRole('searchbox', { name: 'Search text' }), {
    target: { value: 'other words' },
  })
  await click('Search')
  expect(asked('GET', '/api/albums/1/cover-candidates').at(-1)!.url).toContain('?q=other%20words')
})

test.each([
  ['later', 'The search is busy'],
  ['off', 'Searching is turned off on this server'],
])('a search that answers %s says so, and Upload stays', async (status, message) => {
  await open((call) =>
    call.url.includes('/cover-candidates')
      ? json({ status, query: 'x', candidates: [] })
      : undefined,
  )
  await openAlbum('Record 1')
  expect(screen.getByText(new RegExp(message))).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled()
})

test('a slow search says it is searching, and a failed one can be tried again', async () => {
  let answer!: (response: Response) => void
  await open((call) =>
    call.url.includes('/cover-candidates')
      ? new Promise<Response>((done) => (answer = done))
      : undefined,
  )
  await openAlbum('Record 1')
  await wait(250)
  expect(screen.getByText('Searching…')).toBeInTheDocument()
  answer(fail(503, 'MusicBrainz is unwell'))
  await wait()
  expect(screen.getByRole('alert')).toHaveTextContent('MusicBrainz is unwell')
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
})

test('Use this sets the cover and then shows the result', async () => {
  await open((call) => {
    if (call.url.endsWith('/cover-candidate')) {
      albums[0] = cover(1, { hash: HASH, source: 'chosen' })
    }
    return undefined
  })
  await openAlbum('Record 1')
  await click(/^Use this: First Pressing/)
  const [sent] = asked('PUT', '/api/albums/1/cover-candidate')
  expect(sent!.init.body).toBe('{"id":"abc"}')
  expect(screen.getByText('Chosen by hand')).toBeInTheDocument()
  expect(coverVersion.value).toBeGreaterThan(0)
  // It left the list of those without a cover, and stays on screen.
  expect(screen.getByText('1 album without a cover')).toBeInTheDocument()
  expect(screen.getByRole('img', { name: 'Current cover' })).toBeInTheDocument()
})

test('a candidate without an image says so', async () => {
  await open((call) => (call.url.endsWith('/cover-candidate') ? fail(404) : undefined))
  await openAlbum('Record 1')
  await click(/^Use this/)
  expect(screen.getByRole('alert')).toHaveTextContent('has no cover image')
  expect(coverVersion.value).toBe(0)
})

test('Back to automatic forgets the choice', async () => {
  albums = [cover(1, { hash: HASH, source: 'chosen' })]
  await open((call) => {
    if (call.method === 'DELETE') albums = [cover(1)]
    return undefined
  })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show all albums' }))
  await wait()
  await openAlbum('Record 1')
  await click('Back to automatic')
  expect(asked('DELETE', '/api/albums/1/cover')).toHaveLength(1)
  expect(screen.getByText('No cover yet')).toBeInTheDocument()
})

test('Upload takes JPEG, PNG, and WebP by name, and sends the file itself', async () => {
  await open()
  await openAlbum('Record 1')
  const input = screen.getByLabelText('Image to upload')
  expect(input).toHaveAttribute('accept', 'image/jpeg,image/png,image/webp')
  const file = jpeg()
  await pick(file)
  const [sent] = asked('PUT', '/api/albums/1/cover')
  expect(sent!.init.body).toBe(file)
  expect(sent!.init.headers).toMatchObject({ 'Content-Type': 'image/jpeg' })
})

test.each([
  ['over 30 MB', jpeg(30 * 1024 * 1024 + 1), 'over 30 MB. Save a smaller copy'],
  ['not a picture', jpeg(10, 'text/plain'), 'not a JPEG, PNG, or WebP image'],
])('a file %s is refused before it is sent', async (_, file, message) => {
  await open()
  await openAlbum('Record 1')
  await pick(file)
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(asked('PUT', '/api/albums')).toHaveLength(0)
})

test.each([
  ['too many pixels', () => Promise.resolve({ width: 9000, height: 9000, close() {} }), '50 million'],
  ['a broken picture', () => Promise.reject(new Error('bad')), 'cannot be opened'],
])('%s is refused before it is sent', async (_, decode, message) => {
  vi.stubGlobal('createImageBitmap', decode)
  await open()
  vi.stubGlobal('createImageBitmap', decode)
  await openAlbum('Record 1')
  await pick(jpeg())
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(asked('PUT', '/api/albums')).toHaveLength(0)
})

test('what the server refuses is shown, and a lost upload can be sent again', async () => {
  let down = true
  await open((call) => {
    if (call.method !== 'PUT') return undefined
    if (down) throw new TypeError('offline')
    return undefined
  })
  await openAlbum('Record 1')
  await pick(jpeg())
  expect(screen.getByRole('alert')).toHaveTextContent('Check the connection')
  down = false
  await click('Try again')
  expect(asked('PUT', '/api/albums/1/cover')).toHaveLength(2)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('an album that disappears while open is said to be gone', async () => {
  await open((call) => (call.method === 'PUT' ? fail(404) : undefined))
  await openAlbum('Record 1')
  albums = albums.slice(1)
  await pick(jpeg())
  expect(screen.getByText(/There is no album here/)).toBeInTheDocument()
  expect(screen.getByText('1 album without a cover')).toBeInTheDocument()
  await click('Back to albums')
  expect(screen.getByText('Choose an album to see its cover.')).toBeInTheDocument()
})

test('opens at the album of any of its tracks', async () => {
  coversOpen.value = { trackId: 101 }
  await open()
  expect(screen.getByRole('heading', { name: 'Record 1' })).toBeInTheDocument()
})

test('closes by button and by Escape', async () => {
  await open()
  await click('Close covers')
  expect(coversOpen.value).toBeNull()
  void act(() => void (coversOpen.value = {}))
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('Look for missing covers asks first, shows progress, and can be stopped', async () => {
  let state = { running: false, done: 0, total: 0, found: 0 }
  await open((call) => {
    if (call.url !== '/api/cover-lookup') return undefined
    if (call.method === 'POST') state = { running: true, done: 0, total: 40, found: 0 }
    if (call.method === 'DELETE') state = { ...state, running: false }
    return json(state)
  })
  await click('Look for missing covers')
  expect(screen.getByText(/name and artist of every album .* to MusicBrainz/)).toBeInTheDocument()
  expect(asked('POST', '/api/cover-lookup')).toHaveLength(0)
  await click('Start looking')
  expect(screen.getByText('Looking: 0 of 40, 0 found')).toBeInTheDocument()
  state = { running: true, done: 12, total: 40, found: 3 }
  const before = asked('GET', '/api/cover-albums').length
  await wait(2100)
  expect(screen.getByText('Looking: 12 of 40, 3 found')).toBeInTheDocument()
  expect(asked('GET', '/api/cover-albums').length).toBeGreaterThan(before)
  await click('Stop')
  expect(asked('DELETE', '/api/cover-lookup')).toHaveLength(1)
  expect(screen.getByText('Looked at 12 of 40, and found 3.')).toBeInTheDocument()
  // What was found shows elsewhere too.
  expect(coverVersion.value).toBeGreaterThan(0)
})

test('a lookup with nothing to look for says so', async () => {
  await open()
  await click('Look for missing covers')
  await click('Start looking')
  expect(screen.getByText(/There is no album to look for right now/)).toBeInTheDocument()
})

test('providers off: the lookup is refused with a sentence', async () => {
  await open((call) => (call.method === 'POST' ? fail(409) : undefined))
  await click('Look for missing covers')
  await click('Start looking')
  expect(screen.getByRole('alert')).toHaveTextContent('Searching is turned off on this server.')
})

test('the Library settings open the screen', () => {
  coversOpen.value = null
  server()
  render(<LibrarySection />)
  fireEvent.click(screen.getByRole('button', { name: 'Covers' }))
  expect(coversOpen.value).toEqual({})
})

test('the menu of an album and of the song playing open that album', () => {
  coversOpen.value = null
  server()
  render(<Albums title="Albums" albums={[albumRef(7)]} />)
  render(<NowPlaying track={track(9)} />)
  const choose = (menu: string) => {
    fireEvent.click(screen.getByRole('button', { name: menu }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Change cover' }))
  }
  choose('Actions for Record 7')
  expect(coversOpen.value).toEqual({ trackId: 7 })
  choose('Actions for the song playing')
  expect(coversOpen.value).toEqual({ trackId: 9 })
})

test('a new choice changes every cover URL on this device, also a failed one', async () => {
  server()
  render(<Albums title="Albums" albums={[albumRef(7)]} />)
  render(<NowPlaying track={track(9)} />)
  const images = () => Array.from(document.querySelectorAll('img'), (img) => img.getAttribute('src'))
  fireEvent.error(document.querySelector('img.fig-music-thumb')!)
  expect(images()).toEqual(['/api/covers/9?size=300'])
  await act(() => coversChanged())
  const v = coverVersion.value
  expect(images()).toEqual([`/api/covers/7?size=64&v=${v}`, `/api/covers/9?size=300&v=${v}`])
  expect(JSON.parse(localStorage.getItem('fig.coverVersion')!)).toBe(v)
})

test('the lock screen gets the new cover', async () => {
  const session = {
    metadata: null as null | { artwork: { src: string }[] },
    setActionHandler() {},
    setPositionState() {},
  }
  vi.stubGlobal(
    'MediaMetadata',
    class {
      constructor(init: object) {
        Object.assign(this, init)
      }
    },
  )
  const { signal } = await import('@preact/signals')
  const stop = connectMediaSession(
    {
      shown: signal({ trackId: 9 }),
      playing: signal(true),
      position: signal({ positionMs: 0, lengthMs: 1000 }),
      tracks: new Map([[9, track(9)]]),
    } as never,
    session as never,
  )
  expect(session.metadata!.artwork[0]!.src).toBe(coverUrl(9, 300))
  coversChanged()
  expect(session.metadata!.artwork[0]!.src).toBe(`/api/covers/9?size=300&v=${coverVersion.value}`)
  stop()
})
