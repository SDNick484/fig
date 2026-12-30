import { act, render, screen, within } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test } from 'vitest'
import type { Station } from '../api/types'
import { visiblePane } from '../layout/panes'
import { inUse, type InUse } from '../player/inUse'
import { fakeServer, held } from '../playlists/testServer'
import { dismissToast, Toaster } from '../ui/Toast'
import { RadioPane } from './RadioPane'
import { CLASSICAL, JAZZ, setupRadio, TEST_FM, type SetupRadio } from './testRadio'

let one: SetupRadio
let list: Station[]
let server: ReturnType<typeof fakeServer>

const LIST = 'GET /api/radio/stations'
const ADD = 'POST /api/radio/stations'
const user = () => userEvent.setup()
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const rows = () => screen.getAllByRole('listitem').map((row) => row.querySelector('strong')!.textContent)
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

async function choose(person: ReturnType<typeof user>, station: string, action: string) {
  await person.click(button(`Actions for ${station}`))
  await person.click(screen.getByRole('menuitem', { name: action }))
  await answers()
}

beforeEach(() => {
  visiblePane.value = 'radio'
  list = [JAZZ, CLASSICAL, TEST_FM]
  server = fakeServer({ [LIST]: () => ({ body: { stations: list } }) })
  one = setupRadio()
  inUse.value = { radio: one.radio } as unknown as InUse
})
afterEach(() => {
  one.radio.dispose()
  inUse.value = null
  dismissToast()
})

test('lists the stations with their kind, and a tap plays one, marked in words too', async () => {
  const person = user()
  await open()
  expect(rows()).toEqual(['Example Jazz', 'Sample Classical', 'Test FM'])
  expect(button(/Example Jazz MP3, 128 kbps/)).toBeInTheDocument()
  expect(button(/Sample Classical AAC, 96 kbps/)).toBeInTheDocument()

  await person.click(button(/Sample Classical AAC/))
  expect(one.joins()).toMatchObject([{ station: 2 }])
  const row = screen.getAllByRole('listitem')[1]!
  expect(row).toHaveClass('fig-current')
  expect(within(row).getByText('Joining…')).toBeInTheDocument()
  expect(button(/Sample Classical AAC/)).toHaveAttribute('aria-current', 'true')
  await act(() => one.begin())
  expect(within(row).getByText('Playing')).toBeInTheDocument()
  await act(() => one.radio.pause())
  expect(within(row).getByText('Paused')).toBeInTheDocument()
  expect(screen.getAllByRole('listitem')[0]).not.toHaveClass('fig-current')
})

test('the station that plays is a row for the keyboard too', async () => {
  const person = user()
  await open()
  button(/Test FM MP3/).focus()
  await person.keyboard('{Enter}')
  expect(one.joins()).toMatchObject([{ station: 3 }])
})

test('Rename sends the new name and shows it', async () => {
  const person = user()
  server.routes['PATCH /api/radio/stations/1'] = () => {
    list = [{ ...JAZZ, name: 'Evening Jazz' }, CLASSICAL, TEST_FM]
    return { body: list[0] }
  }
  await open()
  await choose(person, 'Example Jazz', 'Rename')
  const field = screen.getByRole('textbox', { name: 'New name for Example Jazz' })
  expect(field).toHaveFocus()
  await person.clear(field)
  await person.type(field, ' Evening Jazz {Enter}')
  await answers()
  expect(server.sent('PATCH /api/radio/stations/1')[0]!.body).toEqual({ name: 'Evening Jazz' })
  expect(rows()[0]).toBe('Evening Jazz')
  expect(button('Actions for Evening Jazz')).toHaveFocus()
})

test('moves show at once and are sent one after another', async () => {
  const person = user()
  const first = held()
  server.routes['PATCH /api/radio/stations/3'] = first.handler
  await open()
  await choose(person, 'Test FM', 'Move up')
  await choose(person, 'Test FM', 'Move up')
  expect(rows()).toEqual(['Test FM', 'Example Jazz', 'Sample Classical'])
  expect(server.sent('PATCH /api/radio/stations/3').map((c) => c.body)).toEqual([{ position: 1 }])
  server.routes['PATCH /api/radio/stations/3'] = () => ({ body: TEST_FM })
  list = [TEST_FM, JAZZ, CLASSICAL]
  first.give({ body: TEST_FM })
  await answers()
  expect(server.sent('PATCH /api/radio/stations/3').map((c) => c.body)).toEqual([
    { position: 1 },
    { position: 0 },
  ])
  expect(server.sent(LIST)).toHaveLength(2)
  await person.click(button('Actions for Test FM'))
  expect(screen.getByRole('menuitem', { name: 'Move up' })).toBeDisabled()
})

test('a move that fails is taken back and said', async () => {
  const person = user()
  server.routes['PATCH /api/radio/stations/1'] = () => ({
    status: 500,
    body: { error: { code: 'x', message: 'The server failed.' } },
  })
  await open()
  await choose(person, 'Example Jazz', 'Move down')
  expect(rows()).toEqual(['Example Jazz', 'Sample Classical', 'Test FM'])
  expect(screen.getByText('Example Jazz could not be moved. The server failed.')).toBeInTheDocument()
})

test('Remove has Undo, and the station that plays goes on playing', async () => {
  const person = user()
  server.routes['DELETE /api/radio/stations/1'] = () => {
    list = [CLASSICAL, TEST_FM]
    return { status: 204 }
  }
  server.routes['POST /api/radio/stations/1/restore'] = () => {
    list = [JAZZ, CLASSICAL, TEST_FM]
    return { body: JAZZ }
  }
  await open()
  await person.click(button(/Example Jazz MP3/))
  await act(() => one.begin())
  await choose(person, 'Example Jazz', 'Remove')
  expect(rows()).toEqual(['Sample Classical', 'Test FM'])
  expect(one.radio.shown.value).toMatchObject({ station: JAZZ, status: 'playing' })
  expect(button('Add address')).toHaveFocus()
  expect(screen.getByText('Removed Example Jazz')).toBeInTheDocument()

  await person.click(button('Undo'))
  await answers()
  expect(rows()).toEqual(['Example Jazz', 'Sample Classical', 'Test FM'])
})

test('a removal that fails puts the station back', async () => {
  const person = user()
  server.routes['DELETE /api/radio/stations/2'] = () => ({
    status: 500,
    body: { error: { code: 'x', message: 'The server failed.' } },
  })
  await open()
  await choose(person, 'Sample Classical', 'Remove')
  expect(rows()).toEqual(['Example Jazz', 'Sample Classical', 'Test FM'])
  expect(screen.getByText('Sample Classical could not be removed. The server failed.')).toBeInTheDocument()
})

test('an empty list says what to do', async () => {
  list = []
  await open()
  expect(
    screen.getByText('No stations yet. Add address takes the address of a stream, or of a .pls or .m3u file.'),
  ).toBeInTheDocument()
})

test('says when the list cannot be loaded, with Retry', async () => {
  const person = user()
  server.routes[LIST] = () => ({ status: 500, body: { error: { code: 'x', message: 'The server failed' } } })
  await open()
  expect(screen.getByRole('alert')).toHaveTextContent('The stations could not be loaded. The server failed.')
  server.routes[LIST] = () => ({ body: { stations: [JAZZ] } })
  await person.click(button('Retry'))
  await answers()
  expect(rows()).toEqual(['Example Jazz'])
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('Add address says that it is trying, and adds the station', async () => {
  const person = user()
  const answer = held()
  server.routes[ADD] = answer.handler
  await open()
  await person.click(button('Add address'))
  const field = screen.getByRole('textbox', { name: 'Address of a stream' })
  expect(field).toHaveFocus()
  await person.type(field, 'http://radio.example.com/live{Enter}')
  expect(screen.getByText('Trying the station…')).toBeInTheDocument()
  expect(button('Add')).toBeDisabled()
  await person.type(field, '{Enter}')
  expect(server.sent(ADD)).toHaveLength(1)
  expect(server.sent(ADD)[0]!.body).toEqual({ address: 'http://radio.example.com/live' })

  const added = { id: 4, name: 'Night Radio', kind: 'mp3', bitrate: 64 } as const
  list = [...list, added]
  answer.give({ status: 201, body: added })
  await answers()
  expect(rows()).toContain('Night Radio')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.getByText('Added Night Radio')).toBeInTheDocument()
  expect(button('Add address')).toHaveFocus()
})

test('Add address says what is wrong, and keeps what was typed', async () => {
  const person = user()
  server.routes[ADD] = () => ({
    status: 502,
    body: { error: { code: 'no_answer', message: 'The station does not answer.' } },
  })
  await open()
  await person.click(button('Add address'))
  const field = screen.getByRole('textbox', { name: 'Address of a stream' })
  await person.type(field, 'radio.example.com/live{Enter}')
  await answers()
  expect(screen.getByRole('alert')).toHaveTextContent('The station does not answer.')
  expect(field).toHaveValue('radio.example.com/live')
  await person.type(field, '{Escape}')
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(button('Add address')).toHaveFocus()
})
