import { afterEach, expect, test, vi } from 'vitest'

afterEach(() => vi.unstubAllGlobals())

test('the radio of the page: an element of its own, the silent clip, and the keys', async () => {
  const played: HTMLMediaElement[] = []
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (this: HTMLMediaElement) {
    played.push(this)
    return Promise.resolve()
  })
  URL.createObjectURL = () => 'blob:quiet'
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))

  const { controls, radio } = await import('./store')
  const { commands } = await import('./commands')
  const { volume } = await import('./volume')
  volume.value = 0.4
  expect(played).toHaveLength(0)
  radio.play({ id: 7, name: 'Example Jazz', kind: 'mp3', bitrate: 128 })
  const [quiet, stream] = played
  expect(quiet).toMatchObject({ src: 'blob:quiet', loop: true, volume: 1 })
  expect(stream!.src).toContain('/api/radio/stations/7/stream?n=')
  expect(stream!.volume).toBe(0.4)
  expect(document.title).toBe('Example Jazz')
  expect(controls.radio.value).toMatchObject({ status: 'joining' })
  commands.current.togglePlay()
  expect(controls.radio.value).toMatchObject({ status: 'paused' })
  radio.stop()
  expect(document.title).toBe('fig')
})
