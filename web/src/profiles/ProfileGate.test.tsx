import { act, fireEvent, render, screen, within } from '@testing-library/preact'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { loginNeeded, profileId } from '../api/client'
import { App } from '../App'
import { deviceSettings, nowPlaying } from '../player/commands'
import { currentProfile, refreshProfiles } from './current'
import { kindAsked, lastChosenAt } from './device'
import { json, profile, refusal, reset, server, settle } from './testServer'

const alex = profile(1, 'Alex')
const sam = profile(2, 'Sam', '#1d6b35')
const JUST_ME = 'Just me: fig remembers you on this device'
const SHARED = 'Shared: fig asks who is listening after a break'

const question = () => screen.queryByRole('dialog')
const choices = () =>
  within(screen.getByRole('list', { name: 'Profiles' }))
    .getAllByRole('button')
    .map((button) => button.textContent)
const press = async (name: string | RegExp) => {
  fireEvent.click(screen.getByRole('button', { name }))
  await settle()
}
const open = async () => {
  const view = render(<App />)
  await settle()
  return view
}

beforeEach(() => {
  window.innerWidth = 1280
  reset()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('first use', () => {
  test('choose a profile, the suggested one first, then say whose device this is', async () => {
    server([alex, sam], undefined, sam.id)
    const { container } = await open()
    expect(screen.getByRole('dialog', { name: 'Who is listening?' })).toBeInTheDocument()
    expect(choices()).toEqual(['SSamSuggested', 'AAlex'])
    // Nothing behind the question can be reached.
    expect(container.querySelector('.fig-app')!.closest('[inert]')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()

    await press(/Sam/)
    expect(profileId.value).toBe(sam.id)
    expect(screen.getByRole('button', { name: JUST_ME })).toBeInTheDocument()
    await press(SHARED)
    expect(deviceSettings.value.shared).toBe(true)
    expect(question()).not.toBeInTheDocument()
    expect(container.querySelector('[inert]')).toBeNull()
  })

  test('the device question is asked once', async () => {
    server([alex])
    const first = await open()
    await press(/Alex/)
    await press(JUST_ME)
    expect(deviceSettings.value.shared).toBe(false)
    first.unmount()
    profileId.value = null
    await open()
    await press(/Alex/)
    expect(question()).not.toBeInTheDocument()
  })

  test('create a profile, with a name and one of eight colors', async () => {
    const { calls } = server([])
    await open()
    const name = screen.getByRole('textbox', { name: 'Name' })
    expect(screen.getByRole('button', { name: 'Create profile' })).toBeDisabled()
    expect(screen.getAllByRole('radio')).toHaveLength(8)
    fireEvent.input(name, { target: { value: '  Jordan ' } })
    fireEvent.click(screen.getByRole('radio', { name: 'Green' }))
    await press('Create profile')
    expect(calls.find((call) => call.method === 'POST')!.body).toEqual({
      name: 'Jordan',
      color: '#1d6b35',
    })
    expect(profileId.value).toBe(99)
    expect(currentProfile.value?.name).toBe('Jordan')
  })

  test('a new profile can be made beside the others, and a refusal is shown', async () => {
    server([alex], (call) => (call.method === 'POST' ? refusal(409, 'That name is taken') : undefined))
    await open()
    await press('New profile')
    fireEvent.input(screen.getByRole('textbox', { name: 'Name' }), { target: { value: 'Alex' } })
    await press('Create profile')
    expect(screen.getByRole('alert')).toHaveTextContent('That name is taken')
    await press('Back')
    expect(choices()).toEqual(['AAlex'])
  })

  test('a list that does not arrive gives a sentence and a Retry button', async () => {
    let broken = true
    server([alex], () => (broken ? refusal(500, 'The database is busy') : undefined))
    await open()
    expect(screen.getByRole('alert')).toHaveTextContent('The database is busy')
    broken = false
    await press('Retry')
    expect(choices()).toEqual(['AAlex'])
  })

  test('loading shows only after 200 ms', async () => {
    vi.useFakeTimers()
    server([alex], () => new Promise<Response>(() => {}))
    await open()
    expect(screen.queryByText('Loading the profiles…')).not.toBeInTheDocument()
    await act(async () => void (await vi.advanceTimersByTimeAsync(250)))
    expect(screen.getByText('Loading the profiles…')).toBeInTheDocument()
  })

  test('an expired login can be renewed from the question', async () => {
    server([alex], () => new Response('', { status: 401 }))
    await open()
    expect(loginNeeded.value).toBe(true)
    expect(within(question()!).getByRole('link', { name: 'Sign in' })).toBeInTheDocument()
  })
})

describe('a chosen profile', () => {
  beforeEach(() => {
    profileId.value = alex.id
    kindAsked.value = true
  })

  test('is kept without asking', async () => {
    server([alex, sam])
    await open()
    expect(question()).not.toBeInTheDocument()
    expect(currentProfile.value).toEqual(alex)
  })

  test('that the server no longer knows brings the choice back', async () => {
    const { remove } = server([alex, sam])
    await open()
    remove(alex.id)
    await act(() => refreshProfiles())
    expect(profileId.value).toBeNull()
    expect(choices()).toEqual(['SSam'])
  })

  test('is followed when it changes', async () => {
    server([alex, sam])
    await open()
    void act(() => void (profileId.value = sam.id))
    await settle()
    expect(currentProfile.value?.name).toBe('Sam')
  })

  test('stays when the list cannot be loaded or read', async () => {
    server([alex], () => json({}))
    await open()
    expect(profileId.value).toBe(alex.id)
    expect(question()).not.toBeInTheDocument()
  })

  test('only the latest answer counts', async () => {
    const answers: ((response: Response) => void)[] = []
    server([alex], () => new Promise<Response>((done) => answers.push(done)))
    await open()
    const late = refreshProfiles()
    answers[1]!(json({ profiles: [alex], suggestedId: null }))
    await settle()
    answers[0]!(json({ profiles: [sam], suggestedId: null }))
    await act(() => late)
    await settle()
    expect(profileId.value).toBe(alex.id)
    expect(currentProfile.value?.name).toBe('Alex')
  })
})

describe('a shared device', () => {
  const START = new Date('2026-03-01T12:00:00Z').getTime()
  const minutes = (n: number) => act(async () => void (await vi.advanceTimersByTimeAsync(n * 60_000)))
  let visibility: DocumentVisibilityState

  const show = async (state: DocumentVisibilityState) => {
    visibility = state
    fireEvent(document, new Event('visibilitychange'))
    await settle()
  }

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(START)
    visibility = 'visible'
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility)
    profileId.value = sam.id
    kindAsked.value = true
    deviceSettings.value = { quality: 'auto', shared: true, lastPlayedAt: START / 1000, theme: 'auto' }
    server([alex, sam])
  })
  afterEach(() => vi.restoreAllMocks())

  test('asks when opened 30 minutes after playback, the current profile first', async () => {
    vi.setSystemTime(START + 30 * 60_000)
    await open()
    expect(choices()).toEqual(['SSamLast used', 'AAlex'])
    await press(/Sam.*Last used/)
    expect(question()).not.toBeInTheDocument()
    expect(profileId.value).toBe(sam.id)
  })

  test('does not ask a minute earlier', async () => {
    vi.setSystemTime(START + 29 * 60_000)
    await open()
    expect(question()).not.toBeInTheDocument()
  })

  test('asks when it comes back into view after a break', async () => {
    await open()
    await show('hidden')
    await minutes(31)
    expect(question()).not.toBeInTheDocument()
    await show('visible')
    expect(question()).toBeInTheDocument()
  })

  test('never asks while music plays, and drops the question when music starts', async () => {
    nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }
    vi.setSystemTime(START + 3_600_000)
    await open()
    expect(question()).not.toBeInTheDocument()
    await show('visible')
    expect(question()).not.toBeInTheDocument()
    void act(() => void (nowPlaying.value = { trackId: 1, positionMs: 0, playing: false }))
    await show('visible')
    expect(question()).toBeInTheDocument()
    void act(() => void (nowPlaying.value = { trackId: 1, positionMs: 0, playing: true }))
    expect(question()).not.toBeInTheDocument()
  })

  test('counts from the last choice when that is later', async () => {
    lastChosenAt.value = START / 1000 + 3600
    vi.setSystemTime(START + 80 * 60_000)
    await open()
    expect(question()).not.toBeInTheDocument()
    await minutes(10)
    await show('visible')
    expect(question()).toBeInTheDocument()
  })

  test('a choice starts the 30 minutes again', async () => {
    vi.setSystemTime(START + 3_600_000)
    await open()
    await press(/Alex/)
    await show('visible')
    expect(question()).not.toBeInTheDocument()
  })

  test('a personal device never asks', async () => {
    deviceSettings.value = { quality: 'auto', shared: false, lastPlayedAt: null, theme: 'auto' }
    vi.setSystemTime(START + 86_400_000)
    await open()
    await show('visible')
    expect(question()).not.toBeInTheDocument()
  })
})
