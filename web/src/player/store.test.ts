import { afterEach, expect, test, vi } from 'vitest'
import { profileId } from '../api/client'
import { track } from '../playlist/fixtures'

afterEach(() => vi.unstubAllGlobals())

const json = (body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }))

test('the player of the page: requests name the profile, and the first tap readies the element', async () => {
  const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue()
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  const fetchMock = vi.fn<(path: string, init: RequestInit) => Promise<Response>>((path) => {
    if (path.startsWith('/api/tracks')) return json({ tracks: [track(1)] })
    if (path.endsWith('/prepare')) {
      return json({ status: 'ready', url: '/api/stream/1/original', mime: 'audio/mpeg', bytes: 1 })
    }
    return json(null)
  })
  vi.stubGlobal('fetch', fetchMock)

  const { player, tracks } = await import('./store')
  profileId.value = 6
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled())
  player.dispatch({ type: 'append', trackIds: [1] })
  await vi.waitFor(() => expect(tracks.get(1)).toBeDefined())

  expect(load).not.toHaveBeenCalled()
  player.play()
  // The one that plays, and the one for the next track.
  expect(load).toHaveBeenCalledTimes(2)
  await vi.waitFor(() => expect(play).toHaveBeenCalled())
  expect(document.title).toBe('Song 1, Alex')
  const profiles = fetchMock.mock.calls.map(([, init]) => new Headers(init.headers).get('X-Fig-Profile'))
  expect(new Set(profiles)).toEqual(new Set(['6']))
  profileId.value = null
  expect(document.title).toBe('fig')
})
