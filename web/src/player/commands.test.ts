import { afterEach, beforeEach, expect, test, vi } from 'vitest'

// Each test loads the modules again, as a page load does.
async function load() {
  vi.resetModules()
  const commands = await import('./commands')
  const client = await import('../api/client')
  return { ...commands, ...client }
}

beforeEach(() => localStorage.clear())
afterEach(() => vi.restoreAllMocks())

const DEFAULTS = { quality: 'auto', shared: false, lastPlayedAt: null, theme: 'auto' }

test('commands do nothing until the player replaces them', async () => {
  const { commands } = await load()
  expect(() => {
    commands.current.append([1])
    commands.current.queue([1])
    commands.current.playNext([1])
    commands.current.playNow([1])
    commands.current.replace([1], { playlistId: 1, name: 'Morning', revision: 2 })
    commands.current.seek(10)
    commands.current.togglePlay()
  }).not.toThrow()
})

test('starts with the defaults and no profile', async () => {
  const { deviceSettings, profileId, nowPlaying } = await load()
  expect(deviceSettings.value).toEqual(DEFAULTS)
  expect(profileId.value).toBeNull()
  expect(nowPlaying.value).toBeNull()
})

test('keeps the device settings and the profile in browser storage', async () => {
  const first = await load()
  first.deviceSettings.value = { quality: 'smaller', shared: true, lastPlayedAt: 1000, theme: 'dark' }
  first.profileId.value = 2
  const second = await load()
  expect(second.deviceSettings.value).toEqual({
    quality: 'smaller',
    shared: true,
    lastPlayedAt: 1000,
    theme: 'dark',
  })
  expect(second.profileId.value).toBe(2)
  second.profileId.value = null
  expect((await load()).profileId.value).toBeNull()
})

test.each(['{broken', 'null', '"text"', '[1]', '{"quality":"loud","shared":"yes"}'])(
  'damaged storage gives the defaults: %s',
  async (stored) => {
    localStorage.setItem('fig.deviceSettings', stored)
    localStorage.setItem('fig.profileId', stored)
    const { deviceSettings, profileId } = await load()
    expect(deviceSettings.value).toEqual(DEFAULTS)
    expect(profileId.value).toBeNull()
  },
)

test.each(['light', 'dark', 'auto'])('keeps the theme %s', async (theme) => {
  localStorage.setItem('fig.deviceSettings', JSON.stringify({ theme }))
  expect((await load()).deviceSettings.value.theme).toBe(theme)
})

test('a stored value without a theme follows the device', async () => {
  localStorage.setItem('fig.deviceSettings', '{"quality":"smaller","shared":true}')
  expect((await load()).deviceSettings.value).toMatchObject({ quality: 'smaller', theme: 'auto' })
})

test('storage that throws does not stop the app', async () => {
  vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
    throw new DOMException('denied', 'SecurityError')
  })
  const { deviceSettings, profileId } = await load()
  expect(() => {
    deviceSettings.value = { ...deviceSettings.value, shared: true }
    profileId.value = 1
  }).not.toThrow()
  expect(deviceSettings.value.shared).toBe(true)
})
