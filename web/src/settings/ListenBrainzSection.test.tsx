import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { App } from '../App'
import { settingsOpen } from '../layout/panes'
import { kindAsked } from '../profiles/device'
import { json, profile, refusal, reset, server, settle, type Call } from '../profiles/testServer'
import type { Account } from './ListenBrainzSection'

const alex = profile(1, 'Alex')
const sam = profile(2, 'Sam')
const TOKEN = 'made-up-token-0001'

const none: Account = {
  status: 'none',
  userName: null,
  waiting: 0,
  pastPlays: 0,
  lastSentAt: null,
  problem: null,
}
const on: Account = { ...none, status: 'on', userName: 'alex-listens' }

beforeEach(() => {
  window.innerWidth = 1280
  reset()
  profileId.value = alex.id
  kindAsked.value = true
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

type Handle = (call: Call) => Response | Promise<Response> | undefined

async function open(handle: Handle) {
  const fake = server([alex, sam], handle)
  // Which profile each ListenBrainz request was for.
  const forProfile: string[] = []
  const inner = fetch
  vi.stubGlobal('fetch', (path: string, init: RequestInit = {}) => {
    if (path.startsWith('/api/listenbrainz')) {
      forProfile.push((init.headers as Record<string, string>)['X-Fig-Profile']!)
    }
    return inner(path, init)
  })
  const view = render(<App />)
  await settle()
  void act(() => void (settingsOpen.value = true))
  await settle()
  return { ...fake, forProfile, view }
}

/** The box, and the answer to each method. */
function answers(table: Partial<Record<string, () => Response | Promise<Response>>>): Handle {
  return (call) =>
    call.path.startsWith('/api/listenbrainz') ? table[`${call.method} ${call.path}`]?.() : undefined
}
const GET = 'GET /api/listenbrainz'
const PUT = 'PUT /api/listenbrainz'
const PAST = 'POST /api/listenbrainz/past'
const DELETE = 'DELETE /api/listenbrainz'

const pass = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
const box = () => within(screen.getByRole('region', { name: 'ListenBrainz' }))
const field = () => box().getByLabelText<HTMLInputElement>('User token')
const press = async (name: string | RegExp) => {
  fireEvent.click(box().getByRole('button', { name }))
  await settle()
}
const paste = async (value = TOKEN) => {
  fireEvent.input(field(), { target: { value } })
  await press('Connect')
}
const sent = (calls: Call[], method: string) =>
  calls.filter((call) => call.method === method && call.path.startsWith('/api/listenbrainz'))

test('the box says what the service is and whose connection it is', async () => {
  await open(answers({ [GET]: () => json(none) }))
  expect(box().getByText(/keeps a history of the music you listen to/)).toBeInTheDocument()
  expect(box().getByText(/Alex’s profile only/)).toBeInTheDocument()
  expect(box().getByRole('link', { name: /ListenBrainz settings page/ })).toHaveAttribute(
    'href',
    'https://listenbrainz.org/settings/',
  )
  expect(box().getByRole('button', { name: 'Connect' })).toBeDisabled()
})

test('the token field is masked and is no login to a browser or a password manager', async () => {
  vi.stubGlobal('CSS', { supports: () => true })
  await open(answers({ [GET]: () => json(none) }))
  expect(field()).toHaveAttribute('type', 'text')
  expect(field()).toHaveClass('fig-listenbrainz-token')
  expect(field()).toHaveAttribute('autocomplete', 'off')
  expect(field()).not.toHaveAttribute('name')
  expect(field()).toHaveAttribute('data-1p-ignore')
  expect(field()).toHaveAttribute('data-lpignore', 'true')
  expect(field()).toHaveAttribute('data-bwignore')
})

test('a browser that cannot mask a text field gets a password field', async () => {
  vi.stubGlobal('CSS', { supports: () => false })
  await open(answers({ [GET]: () => json(none) }))
  expect(field()).toHaveAttribute('type', 'password')
})

test('the token is emptied as soon as it is sent, and goes nowhere but the body', async () => {
  const logs = (['log', 'info', 'warn', 'error', 'debug'] as const).map((level) =>
    vi.spyOn(console, level),
  )
  let answer: (response: Response) => void = () => {}
  const { calls, view } = await open(
    answers({
      [GET]: () => json(none),
      [PUT]: () => new Promise<Response>((done) => (answer = done)),
    }),
  )
  await paste(`  ${TOKEN} `)
  expect(field().value).toBe('')
  expect(box().getByRole('button', { name: 'Connect' })).toBeDisabled()
  expect(sent(calls, 'PUT')).toEqual([
    { method: 'PUT', path: '/api/listenbrainz', body: { token: TOKEN } },
  ])
  answer(json(on))
  await settle()
  expect(box().getByText('alex-listens')).toBeInTheDocument()
  expect(view.baseElement.innerHTML).not.toContain(TOKEN)
  expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).not.toContain(TOKEN)
  expect(calls.map((call) => call.path).join()).not.toContain(TOKEN)
  expect(window.location.href).not.toContain(TOKEN)
  expect(JSON.stringify(logs.map((log) => log.mock.calls))).not.toContain(TOKEN)
})

test('a wrong token is a sentence, and the field is ready for another', async () => {
  await open(
    answers({
      [GET]: () => json(none),
      [PUT]: () => refusal(400, 'ListenBrainz does not know this token'),
    }),
  )
  await paste()
  expect(box().getByRole('alert')).toHaveTextContent('ListenBrainz does not know this token')
  expect(field().value).toBe('')
})

test('ListenBrainz out of reach is a sentence that asks for the token again', async () => {
  await open(
    answers({
      [GET]: () => json(none),
      [PUT]: () => refusal(503, 'ListenBrainz could not check the token now. Try again later.'),
    }),
  )
  await paste()
  expect(box().getByRole('alert')).toHaveTextContent('could not check the token now')
  expect(box().getByRole('alert')).toHaveTextContent('paste the token again')
})

test('a box that cannot load has a sentence and a Retry button', async () => {
  let broken = true
  await open(
    answers({ [GET]: () => (broken ? refusal(500, 'The disk is full') : json(on)) }),
  )
  expect(box().getByRole('alert')).toHaveTextContent('The disk is full')
  broken = false
  await press('Retry')
  expect(box().getByText('alex-listens')).toBeInTheDocument()
  expect(box().queryByRole('alert')).not.toBeInTheDocument()
})

test('after connecting it asks about past plays with their number, and No is the default', async () => {
  const { calls } = await open(
    answers({
      [GET]: () => json(none),
      [PUT]: () => json({ ...on, pastPlays: 1234 }),
    }),
  )
  await paste()
  expect(box().getByText(/Also send 1,234 past plays/)).toBeInTheDocument()
  expect(box().getByRole('button', { name: 'Do not send' })).toHaveFocus()
  await press('Do not send')
  expect(sent(calls, 'POST')).toHaveLength(0)
  expect(box().queryByText(/Also send/)).not.toBeInTheDocument()
  // The question can be reached later.
  await press('Send past plays…')
  expect(box().getByText(/Also send 1,234 past plays/)).toBeInTheDocument()
})

test('past plays are sent only on request', async () => {
  const { calls } = await open(
    answers({
      [GET]: () => json({ ...on, pastPlays: 1 }),
      [PAST]: () => json({ ...on, waiting: 1 }),
    }),
  )
  // Opening the settings again does not ask by itself.
  expect(box().queryByText(/Also send/)).not.toBeInTheDocument()
  await press('Send past plays…')
  expect(box().getByText(/Also send 1 past play /)).toBeInTheDocument()
  await press('Send past plays')
  expect(sent(calls, 'POST')).toHaveLength(1)
  expect(box().getByText('1 play waits to be sent.')).toBeInTheDocument()
  expect(box().queryByRole('button', { name: /past plays/ })).not.toBeInTheDocument()
})

test('with no past plays it does not ask', async () => {
  await open(answers({ [GET]: () => json(none), [PUT]: () => json(on) }))
  await paste()
  expect(box().queryByText(/Also send/)).not.toBeInTheDocument()
  expect(box().queryByRole('button', { name: /past plays/ })).not.toBeInTheDocument()
})

test('shows the account, the last send, how many wait, and the problem', async () => {
  const lastSentAt = 1_770_000_000
  await open(
    answers({
      [GET]: () => json({ ...on, waiting: 3, lastSentAt, problem: 'The last try failed.' }),
    }),
  )
  expect(box().getByText('alex-listens')).toBeInTheDocument()
  expect(
    box().getByText(`Last sent: ${new Date(lastSentAt * 1000).toLocaleString()}`),
  ).toBeInTheDocument()
  expect(box().getByText('3 plays wait to be sent.')).toBeInTheDocument()
  expect(box().getByRole('alert')).toHaveTextContent('The last try failed.')
  expect(box().queryByLabelText('User token')).not.toBeInTheDocument()
})

test('a refused token can be replaced', async () => {
  await open(
    answers({
      [GET]: () =>
        json({ ...on, status: 'refused', pastPlays: 2, problem: 'Paste a new one.' }),
      [PUT]: () => json(on),
    }),
  )
  expect(box().getByRole('alert')).toHaveTextContent('Paste a new one.')
  expect(box().queryByRole('button', { name: /past plays/ })).not.toBeInTheDocument()
  await paste()
  expect(box().queryByRole('alert')).not.toBeInTheDocument()
  expect(box().queryByLabelText('User token')).not.toBeInTheDocument()
})

test('with providers off the box says why and offers no token field', async () => {
  await open(
    answers({ [GET]: () => json({ ...none, status: 'disabled', problem: 'Nothing is sent.' }) }),
  )
  expect(box().getByRole('alert')).toHaveTextContent('Nothing is sent.')
  expect(box().queryByLabelText('User token')).not.toBeInTheDocument()
  expect(box().queryByRole('button', { name: 'Disconnect' })).not.toBeInTheDocument()
})

test('is current when settings open, and every 10 seconds while plays wait', async () => {
  vi.useFakeTimers()
  let waiting = 2
  const { calls } = await open(answers({ [GET]: () => json({ ...on, waiting }) }))
  expect(sent(calls, 'GET')).toHaveLength(1)
  waiting = 1
  await pass(9_999)
  expect(sent(calls, 'GET')).toHaveLength(1)
  await pass(1)
  expect(box().getByText('1 play waits to be sent.')).toBeInTheDocument()
  waiting = 0
  await pass(10_000)
  expect(box().getByText('No plays wait to be sent.')).toBeInTheDocument()
  await pass(60_000)
  expect(sent(calls, 'GET')).toHaveLength(3)
})

test('closing settings stops the looking', async () => {
  vi.useFakeTimers()
  const { calls } = await open(answers({ [GET]: () => json({ ...on, waiting: 2 }) }))
  void act(() => void (settingsOpen.value = false))
  await pass(60_000)
  expect(sent(calls, 'GET')).toHaveLength(1)
})

test('a failed look keeps what was known, and goes on looking', async () => {
  vi.useFakeTimers()
  let broken = false
  await open(
    answers({
      [GET]: () => (broken ? refusal(500, 'The disk is full') : json({ ...on, waiting: 2 })),
    }),
  )
  broken = true
  await pass(10_000)
  expect(box().getByRole('alert')).toHaveTextContent('The disk is full')
  expect(box().getByText('alex-listens')).toBeInTheDocument()
  broken = false
  await pass(10_000)
  expect(box().queryByRole('alert')).not.toBeInTheDocument()
})

test('there is no Retry while a change runs', async () => {
  vi.useFakeTimers()
  let looks = 0
  await open(
    answers({
      [GET]: () => (++looks === 1 ? json({ ...on, waiting: 2 }) : refusal(500, 'No')),
      [DELETE]: () => new Promise<Response>(() => {}),
    }),
  )
  await pass(10_000)
  expect(box().getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  await press('Disconnect')
  await press('Disconnect')
  expect(box().queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
})

test('a slow look that was overtaken does not change the box', async () => {
  vi.useFakeTimers()
  let slow: (response: Response) => void = () => {}
  let looks = 0
  await open(
    answers({
      [GET]: () =>
        ++looks === 2
          ? new Promise<Response>((done) => (slow = done))
          : json({ ...on, waiting: 2 }),
      [DELETE]: () => json(none),
    }),
  )
  await pass(10_000)
  await press('Disconnect')
  await press('Disconnect')
  slow(json({ ...on, waiting: 2 }))
  await settle()
  expect(field()).toBeInTheDocument()
  expect(box().queryByText('alex-listens')).not.toBeInTheDocument()
})

test('Disconnect asks first, and says what stays at ListenBrainz', async () => {
  const { calls } = await open(
    answers({ [GET]: () => json(on), [DELETE]: () => json(none) }),
  )
  await press('Disconnect')
  expect(box().getByText(/Plays already sent stay on ListenBrainz/)).toBeInTheDocument()
  expect(box().getByRole('button', { name: 'Cancel' })).toHaveFocus()
  await press('Cancel')
  expect(sent(calls, 'DELETE')).toHaveLength(0)
  await press('Disconnect')
  await press('Disconnect')
  expect(sent(calls, 'DELETE')).toHaveLength(1)
  expect(box().getByRole('status')).toHaveTextContent('Plays already sent stay on ListenBrainz')
  expect(field()).toBeInTheDocument()
})

test('switching the profile while a request runs shows the other profile’s own box', async () => {
  let answer: (response: Response) => void = () => {}
  let looks = 0
  const { forProfile } = await open(
    answers({
      [GET]: () => json(++looks === 1 ? on : none),
      [DELETE]: () => new Promise<Response>((done) => (answer = done)),
    }),
  )
  await press('Disconnect')
  await press('Disconnect')
  void act(() => void (profileId.value = sam.id))
  await settle()
  expect(box().getByText(/Sam’s profile only/)).toBeInTheDocument()
  answer(json({ ...on, userName: 'alex-listens', pastPlays: 9 }))
  await settle()
  expect(box().queryByText('alex-listens')).not.toBeInTheDocument()
  expect(box().queryByText(/Disconnected/)).not.toBeInTheDocument()
  expect(field()).toBeInTheDocument()
  expect(forProfile).toEqual(['1', '1', '2'])
})
