// The Radio tab in the layouts: there only when the server allows radio.
import { act, render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { App } from '../App'
import { fakeServer } from '../playlists/testServer'
import { reloadStations } from '../radio/stations'
import { visiblePane } from './panes'

const OFF = { status: 403, body: { error: { code: 'radio_off', message: 'Radio is off.' } } }
const ON = { body: { stations: [] } }
let server: ReturnType<typeof fakeServer>
const answers = () => act(() => new Promise<void>((done) => setTimeout(done, 0)))
const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent)

beforeEach(() => {
  window.innerWidth = 1280
  visiblePane.value = 'context'
  server = fakeServer({})
  // The other panes ask for their own things, and may get nothing.
  vi.mocked(fetch).mockImplementation((input, init) => {
    const call = `${init?.method ?? 'GET'} ${input as string}`
    const handler = server.routes[call]
    if (!handler) return new Promise<Response>(() => {})
    return Promise.resolve(handler({ method: 'GET', path: input as string, body: undefined })).then(
      ({ status = 200, body }) =>
        new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
    )
  })
})
afterEach(async () => {
  // The next test starts without a list.
  server.routes['GET /api/radio/stations'] = () => OFF
  await reloadStations()
})

test('the tab comes after Playlists once the list has arrived', async () => {
  server.routes['GET /api/radio/stations'] = () => ON
  render(<App />)
  expect(tabs()).not.toContain('Radio')
  await answers()
  const names = tabs()
  expect(names.indexOf('Radio')).toBe(names.indexOf('Playlists') + 1)
})

test('with radio off it is not there, and the tab in view is another one', async () => {
  server.routes['GET /api/radio/stations'] = () => ON
  render(<App />)
  await answers()
  await userEvent.click(screen.getByRole('tab', { name: 'Radio' }))
  expect(visiblePane.value).toBe('radio')
  server.routes['GET /api/radio/stations'] = () => OFF
  await act(() => reloadStations())
  expect(tabs()).not.toContain('Radio')
  expect(visiblePane.value).toBe('collection')
  expect(screen.getByRole('tab', { name: 'Collection' })).toHaveAttribute('aria-selected', 'true')
})

test('phone: it opens from the Collection pane, as Playlists does', async () => {
  window.innerWidth = 390
  server.routes['GET /api/radio/stations'] = () => ON
  render(<App />)
  await answers()
  await userEvent.click(screen.getByRole('tab', { name: 'Collection' }))
  await userEvent.click(screen.getByRole('button', { name: 'Radio' }))
  expect(screen.getByRole('heading', { name: 'Radio' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add address' })).toBeVisible()
  expect(screen.getByRole('tab', { name: 'Collection' })).toHaveAttribute('aria-selected', 'true')
})

test('phone: with radio off the Collection pane has no button for it', async () => {
  window.innerWidth = 390
  server.routes['GET /api/radio/stations'] = () => OFF
  render(<App />)
  await answers()
  await userEvent.click(screen.getByRole('tab', { name: 'Collection' }))
  expect(screen.queryByRole('button', { name: 'Radio' })).not.toBeInTheDocument()
})

test('asks again after a failure, and the tab does not flash', async () => {
  vi.useFakeTimers()
  server.routes['GET /api/radio/stations'] = () => ({ status: 500, body: {} })
  render(<App />)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
  expect(tabs()).not.toContain('Radio')
  server.routes['GET /api/radio/stations'] = () => ON
  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000)
  })
  expect(tabs()).toContain('Radio')
  vi.useRealTimers()
})
