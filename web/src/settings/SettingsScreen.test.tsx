import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { App } from '../App'
import { settingsOpen } from '../layout/panes'
import { deviceSettings } from '../player/commands'
import { currentProfile } from '../profiles/current'
import { kindAsked } from '../profiles/device'
import { json, profile, refusal, reset, server, settle, type Call } from '../profiles/testServer'

const alex = profile(1, 'Alex')
const sam = profile(2, 'Sam')

const status = {
  state: 'idle',
  trackCount: 1234,
  lastScan: {
    finishedAt: 1_770_000_000,
    added: 5,
    changed: 4,
    moved: 3,
    missing: 2,
    errors: [{ path: 'Albums/<b>odd</b>.mp3', message: 'The name is not UTF-8' }],
  },
}

beforeEach(() => {
  window.innerWidth = 1280
  reset()
  profileId.value = alex.id
  kindAsked.value = true
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function open(handle?: (call: Call) => Response | Promise<Response> | undefined) {
  const fake = server([alex, sam], (call) => {
    const own = handle?.(call)
    if (own) return own
    return call.path === '/api/library/status' ? json(status) : undefined
  })
  render(<App />)
  await settle()
  void act(() => void (settingsOpen.value = true))
  await settle()
  return fake
}

const press = async (name: string | RegExp) => {
  fireEvent.click(screen.getByRole('button', { name }))
  await settle()
}
const type = (label: string, value: string) =>
  fireEvent.input(screen.getByRole('textbox', { name: label }), { target: { value } })
const patches = (calls: Call[]) => calls.filter((call) => call.method === 'PATCH')

test('opens over the app, and closes by button or by Escape', async () => {
  await open()
  const dialog = screen.getByRole('dialog', { name: 'Settings' })
  expect(document.querySelector('.fig-app')).toHaveAttribute('inert')
  expect(within(dialog).getByRole('button', { name: 'Close settings' })).toHaveFocus()
  await press('Close settings')
  expect(settingsOpen.value).toBe(false)
  expect(document.querySelector('[inert]')).toBeNull()
  void act(() => void (settingsOpen.value = true))
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('streaming quality', async () => {
  await open()
  expect(screen.getByRole('radio', { name: 'Automatic: original at home, smaller away' })).toBeChecked()
  fireEvent.click(screen.getByRole('radio', { name: 'Smaller' }))
  expect(deviceSettings.value.quality).toBe('smaller')
  fireEvent.click(screen.getByRole('radio', { name: 'Original' }))
  expect(deviceSettings.value.quality).toBe('original')
})

test('theme', async () => {
  await open()
  expect(screen.getByRole('radio', { name: 'Automatic (follows this device)' })).toBeChecked()
  fireEvent.click(screen.getByRole('radio', { name: 'Dark' }))
  expect(deviceSettings.value.theme).toBe('dark')
  fireEvent.click(screen.getByRole('radio', { name: 'Light' }))
  expect(deviceSettings.value.theme).toBe('light')
})

test('whether the device is shared', async () => {
  await open()
  fireEvent.click(screen.getByRole('radio', { name: 'Shared: fig asks who is listening after a break' }))
  expect(deviceSettings.value.shared).toBe(true)
  fireEvent.click(screen.getByRole('radio', { name: 'Just me: fig remembers you on this device' }))
  expect(deviceSettings.value.shared).toBe(false)
})

test('moodbar style, each with a preview', async () => {
  const { calls } = await open()
  const group = screen.getByRole('group', { name: 'Moodbar style' })
  expect(within(group).getAllByRole('radio')).toHaveLength(5)
  expect(group.querySelectorAll('.fig-settings-mood')).toHaveLength(5)
  expect(within(group).getByRole('radio', { name: 'Normal' })).toBeChecked()
  fireEvent.click(within(group).getByRole('radio', { name: 'Frozen' }))
  expect(within(group).getByRole('radio', { name: 'Frozen' })).toBeChecked()
  await settle()
  expect(patches(calls)[0]).toEqual({
    method: 'PATCH',
    path: '/api/profiles/1',
    body: { settings: { moodbarStyle: 'frozen' } },
  })
  expect(currentProfile.value?.settings.moodbarStyle).toBe('frozen')
})

test('a style that cannot be saved goes back, with a sentence and a Retry button', async () => {
  let broken = true
  await open((call) => (broken && call.method === 'PATCH' ? refusal(500, 'The disk is full') : undefined))
  fireEvent.click(screen.getByRole('radio', { name: 'Happy' }))
  await settle()
  expect(screen.getByRole('radio', { name: 'Normal' })).toBeChecked()
  expect(screen.getByRole('alert')).toHaveTextContent('The disk is full')
  broken = false
  await press('Retry')
  expect(screen.getByRole('radio', { name: 'Happy' })).toBeChecked()
})

test('two quick changes are saved in order, and the last one stands', async () => {
  const answers: (() => void)[] = []
  const { calls } = await open((call) => {
    if (call.method !== 'PATCH') return undefined
    const body = call.body as object
    return new Promise<Response>((done) => answers.push(() => done(json({ ...alex, ...body }))))
  })
  fireEvent.click(screen.getByRole('radio', { name: 'Angry' }))
  fireEvent.click(screen.getByRole('radio', { name: 'Happy' }))
  await settle()
  expect(patches(calls)).toHaveLength(1)
  answers[0]!()
  await settle()
  expect(screen.getByRole('radio', { name: 'Happy' })).toBeChecked()
  answers[1]!()
  await settle()
  expect(currentProfile.value?.settings.moodbarStyle).toBe('happy')
})

test('profile name and color', async () => {
  const { calls } = await open()
  expect(screen.getByRole('button', { name: 'Save profile' })).toBeDisabled()
  type('Name', 'Jordan')
  fireEvent.click(screen.getByRole('radio', { name: 'Red' }))
  await press('Save profile')
  expect(patches(calls)[0]!.body).toEqual({ name: 'Jordan', color: '#b3261e' })
  expect(currentProfile.value?.name).toBe('Jordan')
})

test('the email field starts empty and says so, and shows why the server refuses', async () => {
  const message = 'Email can only be changed from home'
  const { calls } = await open((call) => (call.method === 'PATCH' ? refusal(403, message) : undefined))
  const field = screen.getByRole('textbox', { name: 'Email for remote sign-in' })
  expect(field).toHaveValue('')
  expect(screen.getByText(/never shows a saved address/)).toBeInTheDocument()
  type('Email for remote sign-in', 'alex@example.com')
  await press('Save email')
  expect(patches(calls)[0]!.body).toEqual({ email: 'alex@example.com' })
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(field).toHaveValue('alex@example.com')
})

test('a saved email is confirmed', async () => {
  await open()
  type('Email for remote sign-in', 'alex@example.com')
  await press('Save email')
  expect(screen.getByText('Email saved.')).toBeInTheDocument()
})

test('deleting asks for the name, says what goes, and brings the choice back', async () => {
  const { calls } = await open()
  await press('Delete profile')
  expect(screen.getByText(/plays, ratings, and playlists/)).toBeInTheDocument()
  const final = screen.getByRole('button', { name: 'Delete Alex' })
  type('Type Alex to confirm', 'alex')
  expect(final).toBeDisabled()
  type('Type Alex to confirm', 'Alex')
  await press('Delete Alex')
  expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/profiles/1?confirm=Alex')).toBe(true)
  expect(profileId.value).toBeNull()
  expect(settingsOpen.value).toBe(false)
  expect(screen.getByRole('dialog', { name: 'Who is listening?' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Alex/ })).not.toBeInTheDocument()
})

test('the library with its last scan and errors, as text', async () => {
  await open()
  const library = screen.getByRole('region', { name: 'Library' })
  expect(library).toHaveTextContent('1,234 tracks')
  expect(library).toHaveTextContent('5 added, 4 changed, 3 moved, 2 missing')
  expect(library).toHaveTextContent('Albums/<b>odd</b>.mp3')
  expect(library).toHaveTextContent('The name is not UTF-8')
  expect(library.querySelector('b')).toBeNull()
})

test('an answer with little in it, or more than expected, is accepted', async () => {
  await open((call) =>
    call.path === '/api/library/status' ? json({ state: 'unavailable', extra: 1 }) : undefined,
  )
  const library = screen.getByRole('region', { name: 'Library' })
  expect(library).toHaveTextContent('The music folder cannot be read')
  expect(library).toHaveTextContent('No scan has finished yet')
})

test('a long list of errors is cut short', async () => {
  const errors = Array.from({ length: 80 }, (_, n) => ({ path: `bad${n}`, message: 'Broken' }))
  await open((call) =>
    call.path === '/api/library/status'
      ? json({ ...status, lastScan: { ...status.lastScan, errors } })
      : undefined,
  )
  expect(screen.getByText('and 30 more')).toBeInTheDocument()
})

test('Scan now asks for a scan and follows it to the end', async () => {
  vi.useFakeTimers()
  let now = status
  const { calls } = await open((call) => {
    if (call.method === 'POST' && call.path === '/api/library/scan') {
      now = { ...status, state: 'scanning' }
      return new Response(null, { status: 202 })
    }
    return call.path === '/api/library/status' ? json(now) : undefined
  })
  await press('Scan now')
  expect(screen.getByText('Scanning now.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Scan now' })).toBeDisabled()
  now = { ...status, trackCount: 2000, lastScan: { ...status.lastScan, finishedAt: 1_770_000_100 } }
  await act(async () => void (await vi.advanceTimersByTimeAsync(2100)))
  expect(screen.getByRole('region', { name: 'Library' })).toHaveTextContent('2,000 tracks')
  expect(screen.getByRole('button', { name: 'Scan now' })).toBeEnabled()
  const asked = calls.filter((call) => call.path === '/api/library/status').length
  await act(async () => void (await vi.advanceTimersByTimeAsync(10_000)))
  expect(calls.filter((call) => call.path === '/api/library/status')).toHaveLength(asked)
})

test('a status that does not arrive gives a sentence and a Retry button', async () => {
  let broken = true
  await open((call) =>
    broken && call.path === '/api/library/status' ? refusal(500, 'The database is busy') : undefined,
  )
  expect(screen.getByRole('alert')).toHaveTextContent('The database is busy')
  broken = false
  await press('Retry')
  expect(screen.getByRole('region', { name: 'Library' })).toHaveTextContent('1,234 tracks')
})

test('a saved email can be removed, without knowing whether there is one', async () => {
  const { calls } = await open()
  await press('Remove saved email')
  expect(patches(calls)[0]!.body).toEqual({ email: null })
  expect(screen.getByText('No email is saved now.')).toBeInTheDocument()
  type('Email for remote sign-in', 'alex@example.com')
  expect(screen.queryByText('No email is saved now.')).not.toBeInTheDocument()
  await press('Save email')
  expect(screen.getByText('Email saved.')).toBeInTheDocument()
})

test('removing the email from away shows why the server refuses', async () => {
  const message = 'The email can only be changed from home'
  await open((call) => (call.method === 'PATCH' ? refusal(403, message) : undefined))
  await press('Remove saved email')
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(screen.queryByText('No email is saved now.')).not.toBeInTheDocument()
})
