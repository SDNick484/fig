import { act, fireEvent, render, screen } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { visiblePane } from '../../layout/panes'
import { commands, nowPlaying } from '../../player/commands'
import { clearAnswers } from '../answers'
import { contextTabs } from '../registry'
import { later, pass, serve, setPageVisibility } from '../testHelpers'
import { LyricsTab } from './LyricsTab'

const answer = (more: object = {}) => ({
  status: 'found',
  instrumental: false,
  plain: '',
  lines: null,
  source: 'lrclib',
  ...more,
})
const synced = answer({
  lines: [
    { ms: 1000, text: 'first words' },
    { ms: 2000, text: 'second words' },
    { ms: 2000, text: 'second again' },
    { ms: 3000, text: '' },
    { ms: 4000, text: 'last words' },
  ],
})

const scrollTo = vi.fn<(options: ScrollToOptions) => void>()
const seek = vi.fn<(ms: number) => void>()

const play = (trackId: number, positionMs = 0, playing = true) =>
  void act(() => void (nowPlaying.value = { trackId, positionMs, playing }))
const line = (name: string) => screen.getByRole('button', { name })
const marked = () =>
  screen
    .queryAllByRole('button')
    .filter((button) => button.getAttribute('aria-current') === 'true')
    .map((button) => button.textContent)
const box = () => screen.getByTestId('lyrics-scroll')

beforeEach(() => {
  vi.useFakeTimers()
  clearAnswers()
  nowPlaying.value = null
  visiblePane.value = 'context'
  scrollTo.mockClear()
  seek.mockClear()
  commands.current = { ...commands.current, seek }
  Element.prototype.scrollTo = scrollTo as unknown as typeof Element.prototype.scrollTo
})

afterEach(() => {
  setPageVisibility('visible')
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete (Element.prototype as { scrollTo?: unknown }).scrollTo
})

async function show(body: object, positionMs = 0, playing = true) {
  const fetch = serve(() => body)
  nowPlaying.value = { trackId: 7, positionMs, playing }
  render(<LyricsTab />)
  await pass()
  return fetch
}

test('is the second context tab', () => {
  expect(contextTabs().find((tab) => tab.id === 'lyrics')).toMatchObject({
    label: 'Lyrics',
    order: 20,
  })
})

test('asks for nothing while nothing is playing', () => {
  const fetch = serve(() => answer())
  render(<LyricsTab />)
  expect(screen.getByText('Nothing is playing.')).toBeInTheDocument()
  expect(fetch).not.toHaveBeenCalled()
})

test('asks for the song that plays, once, and keeps the answer for the session', async () => {
  const fetch = await show(answer({ plain: 'words' }))
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(['/api/lyrics/7'])
  play(8)
  await pass()
  play(7)
  await pass()
  expect(fetch).toHaveBeenCalledTimes(2)
})

test('shows Loading only after 200 ms', async () => {
  await show(new Promise(() => {}))
  await pass(150)
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
  await pass(100)
  expect(screen.getByText('Loading…')).toBeInTheDocument()
})

test('a late answer for the song before does not change the screen', async () => {
  const first = later<object>()
  serve((path) => (path.endsWith('/7') ? first.promise : answer({ plain: 'new words' })))
  nowPlaying.value = { trackId: 7, positionMs: 0, playing: true }
  render(<LyricsTab />)
  await pass()
  play(8)
  await pass()
  first.resolve(answer({ plain: 'old words' }))
  await pass()
  expect(screen.getByText('new words')).toBeInTheDocument()
  expect(screen.queryByText('old words')).not.toBeInTheDocument()
})

test('shows plain lyrics as text that can be copied, and names the source', async () => {
  await show(answer({ plain: 'one <b>\ntwo', source: 'text file' }))
  const text = screen.getByTestId('lyrics-plain')
  expect(text.textContent).toBe('one <b>\ntwo')
  expect(screen.getByText('Source: File beside the song')).toBeInTheDocument()
})

test.each([
  ['tag', 'Embedded in the file'],
  ['lrc file', 'File beside the song'],
  ['lrclib', 'LRCLIB'],
  ['Some Service', 'Some Service'],
])('names the source %s', async (source, name) => {
  await show(answer({ plain: 'words', source }))
  expect(screen.getByText(`Source: ${name}`)).toBeInTheDocument()
})

test('says that a song is instrumental', async () => {
  await show(answer({ instrumental: true }))
  expect(screen.getByText('This song is instrumental.')).toBeInTheDocument()
  expect(screen.getByText('Source: LRCLIB')).toBeInTheDocument()
})

test('says that no lyrics were found', async () => {
  await show(answer({ status: 'none', source: '' }))
  expect(screen.getByText('No lyrics found for this song.')).toBeInTheDocument()
  expect(screen.queryByText(/^Source/)).not.toBeInTheDocument()
})

test('says that the service is busy, retries once by itself, and offers Retry', async () => {
  const fetch = await show(answer({ status: 'later', source: '' }))
  expect(screen.getByText(/service is busy/)).toBeInTheDocument()
  await pass(59_000)
  expect(fetch).toHaveBeenCalledTimes(1)
  await pass(1_000)
  expect(fetch).toHaveBeenCalledTimes(2)
  await pass(180_000)
  expect(fetch).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await pass()
  expect(fetch).toHaveBeenCalledTimes(3)
})

test('does not retry by itself while the tab is not shown', async () => {
  const fetch = await show(answer({ status: 'later' }))
  void act(() => void (visiblePane.value = 'collection'))
  await pass(120_000)
  expect(fetch).toHaveBeenCalledTimes(1)
  void act(() => void (visiblePane.value = 'context'))
  setPageVisibility('hidden')
  await pass(120_000)
  expect(fetch).toHaveBeenCalledTimes(1)
  setPageVisibility('visible')
  await pass(60_000)
  expect(fetch).toHaveBeenCalledTimes(2)
})

test('gives a failed request a sentence and a Retry button', async () => {
  let fail = true
  serve(() => (fail ? new Response('', { status: 500 }) : answer({ plain: 'words' })))
  nowPlaying.value = { trackId: 7, positionMs: 0, playing: true }
  render(<LyricsTab />)
  await pass()
  expect(screen.getByText('The lyrics could not be loaded.')).toBeInTheDocument()
  fail = false
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await pass()
  expect(screen.getByText('words')).toBeInTheDocument()
})

test('marks no line before the first, then follows the position between updates', async () => {
  await show(synced, 0)
  expect(marked()).toEqual([])
  await pass(1_000)
  expect(marked()).toEqual(['first words'])
  await pass(1_000)
  expect(marked()).toEqual(['second words', 'second again'])
  await pass(2_000)
  expect(marked()).toEqual(['last words'])
})

test('marks the line of the position it is told, and stands still while paused', async () => {
  await show(synced, 2_500, false)
  expect(marked()).toEqual(['second words', 'second again'])
  await pass(10_000)
  expect(marked()).toEqual(['second words', 'second again'])
  play(7, 4_200, false)
  expect(marked()).toEqual(['last words'])
})

test('sets no timer for the next line while the tab or the page is not shown', async () => {
  await show(synced, 0)
  void act(() => void (visiblePane.value = 'collection'))
  expect(vi.getTimerCount()).toBe(0)
  void act(() => void (visiblePane.value = 'context'))
  expect(vi.getTimerCount()).toBe(1)
  setPageVisibility('hidden')
  expect(vi.getTimerCount()).toBe(0)
})

test('shows an empty line as a gap, not as a button', async () => {
  await show(synced)
  expect(screen.getAllByRole('button')).toHaveLength(4)
  expect(screen.getAllByTestId('lyrics-gap')).toHaveLength(1)
})

test('keeps the marked line a third from the top, scrolling only its own box', async () => {
  const into = vi.fn<() => void>()
  Element.prototype.scrollIntoView = into
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(300)
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return { top: this.textContent === 'first words' ? 450 : 50 } as DOMRect
  })
  await show(synced, 1_200, false)
  expect(scrollTo).toHaveBeenLastCalledWith({ top: 300, behavior: 'smooth' })
  expect(scrollTo.mock.contexts.at(-1)).toBe(box())
  expect(into).not.toHaveBeenCalled()
})

test('jumps instead of scrolling with reduced motion', async () => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(prefers-reduced-motion: reduce)',
  }))
  await show(synced, 1_200, false)
  expect(scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ behavior: 'instant' }))
})

test.each([
  ['a press of the pointer', () => fireEvent.pointerDown(box())],
  ['the wheel', () => fireEvent.wheel(box())],
  ['a touch', () => fireEvent.touchStart(box())],
  ['a key', () => fireEvent.keyDown(box(), { key: 'PageDown' })],
])('pauses following for 5 seconds after %s', async (_, byHand) => {
  await show(synced, 1_000, false)
  byHand()
  scrollTo.mockClear()
  play(7, 2_000, false)
  expect(screen.getByRole('button', { name: 'Follow' })).toBeInTheDocument()
  await pass(4_900)
  expect(scrollTo).not.toHaveBeenCalled()
  await pass(100)
  expect(scrollTo).toHaveBeenCalledOnce()
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
})

test('a scroll event alone does not pause following', async () => {
  await show(synced, 1_000, false)
  fireEvent.scroll(box())
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
})

test('Follow takes up following at once', async () => {
  await show(synced, 1_000, false)
  fireEvent.wheel(box())
  scrollTo.mockClear()
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }))
  await pass()
  expect(scrollTo).toHaveBeenCalledOnce()
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
})

test('tapping a line seeks to it and follows again', async () => {
  await show(synced)
  // A press on a line is a tap, not a scroll: nothing appears under the finger.
  fireEvent.pointerDown(line('last words'))
  fireEvent.touchStart(line('last words'))
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
  fireEvent.touchEnd(line('last words'))
  fireEvent.pointerUp(line('last words'))
  fireEvent.click(line('last words'))
  expect(seek).toHaveBeenCalledWith(4_000)
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
})

test('pauses following when a finger moves, even from a line', async () => {
  await show(synced, 1_000, false)
  fireEvent.touchMove(line('last words'))
  expect(screen.getByRole('button', { name: 'Follow' })).toBeInTheDocument()
})

test('is one tab stop, moved through with the arrow keys', async () => {
  await show(synced, 2_000, false)
  const stops = () =>
    screen
      .getAllByRole('button')
      .filter((button) => button.tabIndex === 0 && button.textContent !== 'Follow')
      .map((button) => button.textContent)
  expect(stops()).toEqual(['second words'])
  void act(() => line('second words').focus())
  fireEvent.keyDown(line('second words'), { key: 'ArrowDown' })
  expect(line('second again')).toHaveFocus()
  fireEvent.keyDown(line('second again'), { key: 'ArrowDown' })
  expect(line('last words')).toHaveFocus()
  expect(stops()).toEqual(['last words'])
  fireEvent.keyDown(line('last words'), { key: 'Home' })
  expect(line('first words')).toHaveFocus()
  fireEvent.keyDown(line('first words'), { key: 'ArrowUp' })
  expect(line('first words')).toHaveFocus()
  fireEvent.keyDown(line('first words'), { key: 'End' })
  expect(line('last words')).toHaveFocus()
  void act(() => line('last words').blur())
  expect(stops()).toEqual(['second words'])
})

test('starts a new song at the top, following', async () => {
  await show(synced, 1_000, false)
  fireEvent.wheel(box())
  play(8, 0, false)
  await pass()
  expect(screen.queryByRole('button', { name: 'Follow' })).not.toBeInTheDocument()
})
