import { expect, test, vi } from 'vitest'
import { FakeAudio, settled } from '../player/fakeAudio'
import { createSilence, quietClip, silenceWorks } from './silence'

test('the clip is long enough to count as music, and is not all zeros', async () => {
  const blob = quietClip()
  const bytes = new DataView(await blob.arrayBuffer())
  expect(blob.type).toBe('audio/wav')
  const rate = bytes.getUint32(24, true)
  const samples = Array.from({ length: (bytes.byteLength - 44) / 2 }, (_, at) =>
    Math.abs(bytes.getInt16(44 + at * 2, true)))
  // Chrome gives a clip of up to 5 seconds no place on the lock screen.
  expect(samples.length / rate).toBeGreaterThan(5)
  const loudest = Math.max(...samples)
  // Chrome takes less than -72 dB for silence. Nobody hears 20 Hz at -60 dB.
  expect(loudest).toBeGreaterThan(20)
  expect(loudest).toBeLessThan(40)
})

test.each([
  ['Mozilla/5.0 (X11; Linux x86_64) Chrome/159.0.0.0 Safari/537.36', 0, true],
  ['Mozilla/5.0 (Linux; Android 10; K) Chrome/159.0.0.0 Mobile Safari/537.36', 5, true],
  ['Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) Mobile/15E148 Safari/604.1', 5, false],
  ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15', 5, false],
  ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15', 0, true],
])('where it plays beside the radio: %s, %i touches', (userAgent, maxTouchPoints, expected) => {
  expect(silenceWorks({ userAgent, maxTouchPoints })).toBe(expected)
})

test('it is made once, starts once, and tells a pause of its own from another one', async () => {
  const audio = new FakeAudio()
  const create = vi.fn(() => audio.element)
  const onPaused = vi.fn()
  const silence = createSilence({ create, onPaused, onBeat: () => {} })
  silence.start()
  silence.start()
  expect(audio.plays).toHaveLength(1)
  silence.stop()
  silence.start()
  await settled()
  silence.stop()
  await settled()
  expect(onPaused).not.toHaveBeenCalled()
  silence.start()
  audio.interrupt()
  expect(onPaused).toHaveBeenCalledOnce()
  expect(create).toHaveBeenCalledOnce()
})
