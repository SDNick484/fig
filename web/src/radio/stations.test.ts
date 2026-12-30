import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Station } from '../api/types'

const jazz: Station = { id: 1, name: 'Example Jazz', kind: 'mp3', bitrate: 128 }
const classical: Station = { id: 2, name: 'Sample Classical', kind: 'aac', bitrate: null }

const answer = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const refused = (code: string, status: number) => answer({ error: { code, message: 'No' } }, status)

let fetchMock: ReturnType<typeof vi.fn<(path: string) => Promise<Response>>>
let one: typeof import('./stations')
beforeEach(async () => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  vi.resetModules()
  one = await import('./stations')
})
afterEach(() => vi.unstubAllGlobals())

test('the list, null until it was loaded', async () => {
  expect(one.stations.value).toBeNull()
  expect(one.radioOff.value).toBe(false)
  fetchMock.mockResolvedValueOnce(answer({ stations: [jazz, classical] }))
  await one.reloadStations()
  expect(fetchMock.mock.lastCall![0]).toBe('/api/radio/stations')
  expect(one.stations.value).toEqual([jazz, classical])
})

test('a server without radio, and one that has it again', async () => {
  fetchMock.mockResolvedValueOnce(answer({ stations: null }))
  await one.reloadStations()
  expect(one.radioOff.value).toBe(true)
  expect(one.stations.value).toBeNull()
  fetchMock.mockResolvedValueOnce(answer({ stations: [jazz] }))
  await one.reloadStations()
  expect(one.radioOff.value).toBe(false)
  expect(one.stations.value).toEqual([jazz])
})

test('a failure is told, and the list stays', async () => {
  fetchMock.mockResolvedValueOnce(answer({ stations: [jazz] }))
  await one.reloadStations()
  fetchMock.mockResolvedValueOnce(refused('server_error', 500))
  await expect(one.reloadStations()).rejects.toMatchObject({ code: 'server_error' })
  expect(one.stations.value).toEqual([jazz])
  expect(one.radioOff.value).toBe(false)
})

test('only the latest answer counts', async () => {
  let first: (response: Response) => void = () => {}
  fetchMock.mockReturnValueOnce(new Promise((resolve) => (first = resolve)))
  fetchMock.mockResolvedValueOnce(answer({ stations: [classical] }))
  const early = one.reloadStations()
  await one.reloadStations()
  first(answer({ stations: [jazz] }))
  await early
  expect(one.stations.value).toEqual([classical])
})
