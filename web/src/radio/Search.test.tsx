import { act, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Station } from '../api/types'
import { visiblePane } from '../layout/panes'
import { inUse } from '../player/inUse'
import { fakeServer, held } from '../playlists/testServer'
import { dismissToast, Toaster } from '../ui/Toast'
import { RadioPane } from './RadioPane'
import { JAZZ } from './testRadio'

let list: Station[]
let server: ReturnType<typeof fakeServer>

const LIST = 'GET /api/radio/stations'
const ADD = 'POST /api/radio/stations'
const search = (words: string) => `GET /api/radio/search?q=${words}`
const found = (n: number, name: string, stationId: number | null = null) => ({
  directoryId: `0000000${n}-1111-4111-8111-111111111111`,
  name,
  kind: 'aac' as const,
  bitrate: 96,
  country: 'Switzerland',
  stationId,
})
const CLASSICAL = found(2, 'Sample Classical')
const answer = (...results: object[]) => () => ({ body: { results } })

const user = () => userEvent.setup()
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const field = () => screen.getByRole('searchbox', { name: 'Search the station directory' })
const names = () => screen.queryAllByRole('listitem').map((row) => row.querySelector('strong')!.textContent)
const answers = () => act(() => new Promise<void>((done) => setTimeout(done, 0)))

async function open() {
  render(
    <>
      <RadioPane />
      <Toaster />
    </>,
  )
  await answers()
}

async function look(person: ReturnType<typeof user>, words: string) {
  await person.clear(field())
  await person.type(field(), `${words}{Enter}`)
  await answers()
}

beforeEach(() => {
  visiblePane.value = 'radio'
  list = [JAZZ]
  server = fakeServer({
    [LIST]: () => ({ body: { stations: list } }),
    [search('sample')]: answer(CLASSICAL, found(3, 'Example Jazz', JAZZ.id)),
  })
  inUse.value = null
})
afterEach(() => {
  vi.useRealTimers()
  dismissToast()
})

test('nothing is sent until the form is sent', async () => {
  const person = user()
  await open()
  await person.type(field(), 'sample')
  await act(() => new Promise<void>((done) => setTimeout(done, 1100)))
  expect(server.calls.filter((call) => call.path.includes('search'))).toEqual([])
  expect(screen.getByText(/these words to Radio Browser/)).toBeInTheDocument()
  await person.click(button('Search'))
  await answers()
  expect(server.sent(search('sample'))).toHaveLength(1)
})

test('shows the results in place of the list, and says which are in it already', async () => {
  const person = user()
  await open()
  await look(person, 'sample')
  expect(names()).toEqual(['Sample Classical', 'Example Jazz'])
  expect(screen.getAllByText('AAC, 96 kbps, Switzerland')).toHaveLength(2)
  expect(button('Add Sample Classical')).toHaveTextContent('Add')
  expect(button('Example Jazz is in your list')).toHaveAttribute('aria-disabled', 'true')
  await person.click(button('Close search'))
  expect(names()).toEqual(['Example Jazz'])
  expect(field()).toHaveValue('')
  expect(field()).toHaveFocus()
})

test('adds a result by its id, says so, and keeps the focus', async () => {
  const person = user()
  const slow = held()
  server.routes[ADD] = slow.handler
  await open()
  await look(person, 'sample')
  await person.click(button('Add Sample Classical'))
  await person.click(button('Adding Sample Classical'))
  expect(server.sent(ADD)).toHaveLength(1)
  expect(server.sent(ADD)[0]!.body).toEqual({ directoryId: CLASSICAL.directoryId })
  const station = { id: 7, name: 'Sample Classical', kind: 'aac', bitrate: 96 } as Station
  list = [JAZZ, station]
  slow.give({ status: 201, body: station })
  await answers()
  expect(screen.getByText('Added Sample Classical')).toBeInTheDocument()
  expect(button('Sample Classical is in your list')).toHaveFocus()
  expect(server.sent(LIST).length).toBeGreaterThan(1)
})

test('a station that does not play says why, in its row', async () => {
  const person = user()
  server.routes[ADD] = () => ({ status: 502, body: { error: { code: 'no_answer', message: 'The station does not answer' } } })
  await open()
  await look(person, 'sample')
  await person.click(button('Add Sample Classical'))
  await answers()
  const row = screen.getAllByRole('listitem')[0]!
  expect(within(row).getByRole('alert')).toHaveTextContent('The station does not answer.')
  expect(button('Add Sample Classical')).not.toHaveAttribute('aria-disabled', 'true')
})

test('a search that is overtaken is dropped', async () => {
  const person = user()
  const slow = held()
  server.routes[search('old')] = slow.handler
  await open()
  await look(person, 'old')
  const signal = vi.mocked(fetch).mock.calls.at(-1)![1]!.signal!
  expect(signal.aborted).toBe(false)
  await look(person, 'sample')
  expect(signal.aborted).toBe(true)
  slow.give({ body: { results: [found(4, 'Old Answer')] } })
  await answers()
  expect(names()).toEqual(['Sample Classical', 'Example Jazz'])
})

test('closing drops the search, and its late answer changes nothing', async () => {
  const person = user()
  const slow = held()
  server.routes[search('old')] = slow.handler
  await open()
  await look(person, 'old')
  await person.type(field(), '{Escape}')
  slow.give({ body: { results: [found(4, 'Old Answer')] } })
  await answers()
  expect(names()).toEqual(['Example Jazz'])
})

test('says Searching only when the answer is slow', async () => {
  const person = user()
  server.routes[search('old')] = held().handler
  await open()
  await look(person, 'old')
  expect(screen.queryByText('Searching…')).not.toBeInTheDocument()
  await act(() => new Promise<void>((done) => setTimeout(done, 250)))
  expect(screen.getByText('Searching…')).toBeInTheDocument()
})

test('says when nothing was found', async () => {
  const person = user()
  server.routes[search('none')] = answer()
  await open()
  await look(person, 'none')
  expect(screen.getByText(/No stations found/)).toBeInTheDocument()
})

test('a directory that does not answer is said so, with Retry', async () => {
  const person = user()
  const message = 'The station directory does not answer. Adding by address still works'
  server.routes[search('jazz')] = () => ({ status: 502, body: { error: { code: 'directory_unreachable', message } } })
  await open()
  await look(person, 'jazz')
  expect(screen.getByRole('alert')).toHaveTextContent(`${message}.`)
  expect(button('Add address')).toBeInTheDocument()
  server.routes[search('jazz')] = answer(CLASSICAL)
  await person.click(button('Retry'))
  await answers()
  expect(names()).toEqual(['Sample Classical'])
})

test('words are sent as one value', async () => {
  const person = user()
  server.routes[search('rock%20%26%20roll%20%23%201')] = answer()
  await open()
  await look(person, '  rock & roll # 1 ')
  expect(screen.getByText(/No stations found/)).toBeInTheDocument()
})
