import { act } from '@testing-library/preact'
import { vi } from 'vitest'
import { loginNeeded, profileId } from '../api/client'
import type { Profile } from '../api/types'
import { settingsOpen, visiblePane } from '../layout/panes'
import { deviceSettings, nowPlaying } from '../player/commands'
import { forgetProfiles } from './current'
import { afterBreak, kindAsked, lastChosenAt, switching } from './device'

// A stand in for the server, and a clean start, for the tests of these screens.

export const profile = (id: number, name: string, color = '#1f5fa8'): Profile => ({
  id,
  name,
  color,
  settings: { moodbarStyle: 'normal' },
})

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

export const refusal = (status: number, message: string) =>
  json({ error: { code: 'refused', message } }, status)

export interface Call {
  method: string
  path: string
  body: unknown
}

type Handler = (call: Call) => Response | Promise<Response> | undefined

/** Stubs fetch. `handle` answers first; what it leaves alone gets the usual answer. */
export function server(people: Profile[], handle: Handler = () => undefined, suggestedId: number | null = null) {
  const calls: Call[] = []
  let list = [...people]
  vi.stubGlobal('fetch', (path: string, init: RequestInit = {}) => {
    // The rest of the app around these screens, which no test here is about.
    if (path === '/api/context/home') {
      return Promise.resolve(json({ recent: [], newest: [], favorites: [] }))
    }
    if (path === '/api/device/state') return Promise.resolve(json(null))
    if (path === '/api/radio/stations') return Promise.resolve(json({ stations: [] }))
    const call: Call = {
      method: init.method ?? 'GET',
      path,
      body: typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined,
    }
    calls.push(call)
    const own = handle(call)
    if (own) return Promise.resolve(own)
    const [route = ''] = path.split('?')
    const id = Number(route.split('/')[3])
    if (route === '/api/profiles' && call.method === 'GET') {
      return Promise.resolve(json({ profiles: list, suggestedId }))
    }
    if (route === '/api/profiles') {
      const added = { ...profile(99, ''), ...(call.body as Partial<Profile>) }
      list = [...list, added]
      return Promise.resolve(json(added))
    }
    if (call.method === 'PATCH') {
      const changes = { ...(call.body as Partial<Profile> & { email?: string }) }
      delete changes.email
      list = list.map((one) => (one.id === id ? { ...one, ...changes } : one))
      return Promise.resolve(json(list.find((one) => one.id === id)))
    }
    if (call.method === 'DELETE') {
      list = list.filter((one) => one.id !== id)
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (route === '/api/listenbrainz') {
      const account = { status: 'none', userName: null, waiting: 0, pastPlays: 0 }
      return Promise.resolve(json({ ...account, lastSentAt: null, problem: null }))
    }
    if (route === '/api/similar/settings') {
      return Promise.resolve(json({ similarArtists: false, disabled: false }))
    }
    if (route === '/api/library/status') {
      return Promise.resolve(json({ state: 'idle', trackCount: 0, lastScan: null }))
    }
    return Promise.resolve(refusal(404, 'Not found'))
  })
  return { calls, remove: (id: number) => (list = list.filter((one) => one.id !== id)) }
}

export function reset(): void {
  profileId.value = null
  loginNeeded.value = false
  deviceSettings.value = { quality: 'auto', shared: false, lastPlayedAt: null, theme: 'auto' }
  nowPlaying.value = null
  kindAsked.value = false
  lastChosenAt.value = null
  switching.value = false
  afterBreak.value = false
  settingsOpen.value = false
  visiblePane.value = 'context'
  forgetProfiles()
}

/** Lets answers arrive, with real or fake timers. */
export async function settle(): Promise<void> {
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0)
    else await new Promise((done) => setTimeout(done, 0))
  })
}
