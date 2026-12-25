import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { createEngine, type Source } from './engine'
import { FakeAudio, MEDIA_ERROR, settled } from './fakeAudio'
import { fileLengthIsExact, twoPlayersWork } from './gapless'

const source = (n: number, more: Partial<Source> = {}): Source => ({
  trackId: n, rowKey: `row${n}`, url: `/api/stream/${n}/original`, mime: 'audio/flac', bytes: 4, ...more,
})

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

/** Track 1 plays in `a`, is 200 s long, and has `left` seconds to go. Track 2 is ready in `b`. */
async function nearTheEnd(left: number, more: Partial<Source> = {}) {
  const a = new FakeAudio()
  const b = new FakeAudio()
  const live = new Set<string>()
  let blobs = 0
  const engine = createEngine({
    audio: a.element,
    spare: b.element,
    network: new EventTarget(),
    fetch: () => Promise.resolve(new Response('song')),
    createObjectURL: () => {
      const url = `blob:${++blobs}`
      live.add(url)
      return url
    },
    revokeObjectURL: (url) => void live.delete(url),
  })
  const advanced: string[] = []
  let ends = 0
  engine.onAdvance((key) => advanced.push(key))
  engine.onEnd(() => void ends++)
  engine.load(source(1, more), { autoplay: true })
  await a.ready(200)
  engine.setNext(source(2, more))
  a.buffer(200)
  a.advance(1)
  await vi.advanceTimersByTimeAsync(500)
  await vi.waitFor(() => expect(b.src).toBe('blob:1'))
  await b.ready(100)
  a.advance(199 - left)
  /** Time passes, and is heard in the elements that play. */
  const pass = async (ms: number) => {
    for (let t = 0; t < ms; t += 10) {
      for (const one of [a, b]) {
        if (one.paused || !one.src) continue
        if (one.currentTime + 0.01 >= one.duration - 1e-6) one.finish()
        else one.advance(0.01)
      }
      await vi.advanceTimersByTimeAsync(10)
    }
  }
  const sounding = () => [a, b].filter((one) => !one.paused && one.src !== '').map((one) => (one === a ? 'a' : 'b'))
  return { a, b, live, engine, advanced, ends: () => ends, pass, sounding }
}

describe('the change to the next track', () => {
  test('is made by the clock, in the element that has it open', async () => {
    const { a, b, live, engine, advanced, pass, sounding } = await nearTheEnd(0.2)
    await pass(100)
    expect(b.plays).toEqual([])
    await vi.advanceTimersByTimeAsync(0)
    await pass(120)
    expect(b.plays).toEqual([{ src: 'blob:1', during: null }])
    expect(a.loads).toEqual([source(1).url])
    expect(advanced).toEqual(['row2'])
    expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'playing', durationMs: 100_000 })
    await pass(400)
    expect(sounding()).toEqual(['b'])
    expect(advanced).toEqual(['row2'])
    // The old track is not kept in memory, and the new one is.
    expect(a.src).toBe('')
    expect(live).toEqual(new Set(['blob:1']))
  })

  test('never shows anything but playing', async () => {
    const { engine, pass } = await nearTheEnd(0.2)
    const seen = new Set<string>()
    const stop = engine.state.subscribe(({ status }) => void seen.add(status))
    await pass(500)
    stop()
    expect(seen).toEqual(new Set(['playing']))
  })

  test('goes back and forth between the two over many tracks', async () => {
    const { a, b, live, engine, advanced, pass, sounding } = await nearTheEnd(0.1)
    await pass(400)
    for (let n = 3; n < 7; n++) {
      const [on, off] = n % 2 ? [b, a] : [a, b]
      engine.setNext(source(n))
      on.buffer(100)
      await pass(600)
      await vi.waitFor(() => expect(off.src).toBe(`blob:${n - 1}`))
      await off.ready(100)
      on.advance(100 - on.currentTime - 0.1)
      await pass(500)
      expect(sounding()).toEqual([n % 2 ? 'a' : 'b'])
      expect(live).toEqual(new Set([`blob:${n - 1}`]))
    }
    expect(advanced).toEqual(['row2', 'row3', 'row4', 'row5', 'row6'])
  })

  test('waits for the end when the length may be wrong', async () => {
    const { a, b, advanced } = await nearTheEnd(0.2, { mime: 'audio/mpeg' })
    // The file plays on past the length that the browser had guessed.
    for (let t = 0; t < 40; t++) {
      a.advance(0.01)
      await vi.advanceTimersByTimeAsync(10)
    }
    expect([b.plays, advanced]).toEqual([[], []])
    a.finish()
    expect(b.plays).toHaveLength(1)
    expect(advanced).toEqual(['row2'])
  })

  test('is not made early when the position stands still', async () => {
    const { b, advanced } = await nearTheEnd(0.2)
    await vi.advanceTimersByTimeAsync(1000)
    expect([b.plays, advanced]).toEqual([[], []])
  })

  test('is not made when the browser pauses in the last moment', async () => {
    const { a, b, advanced } = await nearTheEnd(0.2)
    await vi.advanceTimersByTimeAsync(180)
    a.advance(0.18)
    a.interrupt()
    await vi.advanceTimersByTimeAsync(500)
    expect([b.plays, advanced]).toEqual([[], []])
  })

  test('uses one element when the other is not ready', async () => {
    const { a, b, advanced, engine } = await nearTheEnd(5)
    b.fail(MEDIA_ERROR.unsupported)
    a.finish()
    expect(b.plays).toEqual([])
    expect(a.plays.at(-1)).toEqual({ src: 'blob:1', during: 'ended' })
    expect(advanced).toEqual(['row2'])
    expect(engine.state.value.status).toBe('loading')
  })

  test('is called off at the last chance, and the track still plays to its end', async () => {
    const { a, b, engine, advanced, ends } = await nearTheEnd(0.2)
    engine.onEnding(() => engine.setNext(null))
    // At the time of the change, a moment is left.
    a.advance(0.18)
    await vi.advanceTimersByTimeAsync(200)
    expect([a.paused, engine.state.value.status, ends()]).toEqual([false, 'playing', 0])
    a.finish()
    expect([b.plays, b.src, advanced, ends()]).toEqual([[], '', [], 1])
  })

  test('falls back to the first element for good when the second may not play', async () => {
    const { a, b, live, engine, advanced } = await nearTheEnd(5)
    b.refusePlay = true
    a.finish()
    await settled()
    expect(a.src).toBe('blob:1')
    expect(a.paused).toBe(false)
    expect(b.src).toBe('')
    await a.ready(100)
    expect(live).toEqual(new Set(['blob:1']))
    expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'playing' })
    expect(advanced).toEqual(['row2'])
    engine.setNext(source(3))
    a.finish()
    expect(a.src).toBe(source(3).url)
    expect(b.plays).toHaveLength(1)
  })
})

describe('within 200 ms of the end, two tracks are never heard at once', () => {
  // Before the change, and just after it, while the old track still has its last moment.
  test.each([0.2, 0.1, 0.05])('a seek with %s s left', async (left) => {
    const { b, engine, advanced, pass, sounding } = await nearTheEnd(left)
    engine.seek(50_000)
    await pass(1000)
    expect(sounding()).toEqual(['a'])
    expect([b.plays, advanced]).toEqual([[], []])
    expect(engine.state.value.rowKey).toBe('row1')
  })

  test.each([0.2, 0.1, 0.05])('a pause with %s s left', async (left) => {
    const { a, b, engine, advanced, pass, sounding } = await nearTheEnd(left)
    engine.pause()
    await pass(1000)
    expect(sounding()).toEqual([])
    expect(advanced).toEqual([])
    engine.play()
    await settled()
    expect(sounding()).toEqual(['a'])
    a.advance(0)
    await pass(500)
    expect(sounding()).toEqual(['b'])
    expect(b.plays).toHaveLength(1)
  })

  test.each([0.2, 0.1, 0.05])('another next track with %s s left', async (left) => {
    const { b, engine, advanced, pass, sounding } = await nearTheEnd(left)
    engine.setNext(source(3))
    await pass(500)
    expect(b.plays).toEqual([])
    expect(advanced).toEqual(['row3'])
    expect(sounding()).toEqual(['a'])
  })

  test('no next track any more', async () => {
    const { engine, advanced, ends, pass, sounding } = await nearTheEnd(0.1)
    engine.setNext(null)
    await pass(500)
    expect([sounding(), advanced, ends()]).toEqual([[], [], 1])
  })

  test.each([
    ['a pause', [], (engine: ReturnType<typeof createEngine>) => engine.pause()],
    ['a seek', ['b'], (engine: ReturnType<typeof createEngine>) => engine.seek(50_000)],
    ['another track', ['b'], (engine: ReturnType<typeof createEngine>) => engine.load(source(9), { autoplay: true })],
  ] as const)('%s while the old track has its last moment', async (_, expected, act) => {
    const { a, engine, pass, sounding } = await nearTheEnd(0.2)
    // The clock says that the track is over, and the element is a moment behind.
    a.advance(0.18)
    await vi.advanceTimersByTimeAsync(200)
    expect(engine.state.value.rowKey).toBe('row2')
    expect(sounding()).toEqual(['a', 'b'])
    act(engine)
    expect(sounding()).toEqual(expected)
    await pass(500)
    expect(sounding()).toEqual(expected)
  })

  test('an old track that does not end is cut off', async () => {
    const { a, sounding } = await nearTheEnd(0.2)
    a.advance(0.18)
    await vi.advanceTimersByTimeAsync(200)
    await vi.advanceTimersByTimeAsync(300)
    expect(sounding()).toEqual(['b'])
  })
})

test.each([
  ['Mozilla/5.0 (X11; Linux x86_64) Chrome/140.0 Safari/537.36', 0, true],
  ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36', 10, true],
  ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/18.0 Safari/605.1.15', 0, true],
  ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/18.0 Safari/605.1.15', 5, false],
  ['Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148 Safari/604.1', 5, false],
  ['Mozilla/5.0 (Linux; Android 15) Chrome/140.0 Mobile Safari/537.36', 5, false],
])('two players in %s with %s touch points: %s', (userAgent, maxTouchPoints, expected) => {
  expect(twoPlayersWork({ userAgent, maxTouchPoints })).toBe(expected)
})

describe('whether a length can be trusted', () => {
  const frame = (tag: string) => [255, 251, 144, 0, ...new Array<number>(32).fill(0), ...new TextEncoder().encode(tag)]
  const id3 = [...new TextEncoder().encode('ID3'), 4, 0, 0, 0, 0, 1, 2]
  test.each([
    ['an MP3 that says so', frame('Info'), 'audio/mpeg', true],
    ['one with a variable bit rate', frame('Xing'), 'audio/mpeg', true],
    ['one after its tags', [...id3, ...new Array<number>(130).fill(0), ...frame('Info')], 'audio/mpeg', true],
    ['one that does not', frame('    '), 'audio/mpeg', false],
    ['an empty one', [], 'audio/mpeg', false],
    ['FLAC', [], 'audio/flac', true],
    ['bare AAC', [], 'audio/aac', false],
  ])('%s', async (_, bytes, mime, expected) => {
    expect(await fileLengthIsExact(new Blob([new Uint8Array(bytes)]), mime)).toBe(expected)
  })
})
