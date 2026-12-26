import { effect } from '@preact/signals'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { createEngine, type Source } from './engine'
import { FakeAudio, MEDIA_ERROR, settled } from './fakeAudio'

const source = (n: number, more: Partial<Source> = {}): Source => ({
  trackId: n,
  rowKey: `row${n}`,
  url: `/api/stream/${n}/original`,
  mime: 'audio/mpeg',
  bytes: 4,
  ...more,
})
const url = (n: number) => source(n).url

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

type Answer = Response | Error

function setup() {
  const audio = new FakeAudio()
  const network = new EventTarget()
  const live = new Set<string>()
  const requests: { url: string; headers: Headers; signal: AbortSignal }[] = []
  // What the server answers, by URL. With no entry the request stays open.
  const answers = new Map<string, () => Answer>()
  let blobs = 0
  const engine = createEngine({
    audio: audio.element,
    network,
    fetch: (input, init) =>
      new Promise((resolve, reject) => {
        const signal = init!.signal!
        requests.push({ url: input as string, headers: new Headers(init!.headers), signal })
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        const answer = answers.get(input as string)?.()
        if (answer instanceof Response) resolve(answer)
        else if (answer) reject(answer)
      }),
    createObjectURL: () => {
      const blob = `blob:${++blobs}`
      live.add(blob)
      return blob
    },
    revokeObjectURL: (blob) => void live.delete(blob),
  })
  const advanced: string[] = []
  const undecodable: Source[] = []
  let ends = 0
  engine.onAdvance((rowKey) => advanced.push(rowKey))
  engine.onEnd(() => void ends++)
  engine.onUndecodable((failed) => undecodable.push(failed))

  const status = () => engine.state.value.status
  /** Loads a track and lets it play, with its first seconds in the buffer. */
  const playing = async (n = 1, seconds = 200) => {
    engine.load(source(n), { autoplay: true })
    await audio.ready(seconds)
    audio.advance(1)
  }
  /** Time passes while music is heard. */
  const listen = async (seconds: number) => {
    for (let t = 0; t < seconds; t += 0.5) {
      audio.advance(0.5)
      await vi.advanceTimersByTimeAsync(500)
    }
  }
  /** Time passes and the position stands still. */
  const wait = (seconds: number) => vi.advanceTimersByTimeAsync(seconds * 1000)
  /** Plays track 1 with track 2 downloaded in full. */
  const withNextHeld = async () => {
    answers.set(url(2), () => new Response('song'))
    await playing(1)
    engine.setNext(source(2))
    audio.buffer(200)
    await listen(1)
    await vi.waitFor(() => expect(live.size).toBe(1))
  }
  return {
    audio, network, live, requests, answers, engine, advanced, undecodable, status, playing,
    listen, wait, withNextHeld, ends: () => ends,
  }
}

describe('loading and playing', () => {
  test('starts idle', () => {
    const { engine } = setup()
    expect(engine.state.value).toEqual({
      rowKey: null, status: 'idle', positionMs: 0, durationMs: 0,
    })
    engine.play()
    engine.pause()
    engine.seek(1000)
    expect(engine.state.value.status).toBe('idle')
  })

  test('loads, plays, and reports position and length', async () => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true })
    expect(audio.plays).toHaveLength(1)
    expect(engine.state.value).toMatchObject({ rowKey: 'row1', status: 'loading' })
    await audio.ready(200)
    audio.advance(1.5)
    expect(engine.state.value).toEqual({
      rowKey: 'row1', status: 'playing', positionMs: 1500, durationMs: 200_000,
    })
  })

  test('without autoplay it is paused and makes no sound', async () => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: false, startMs: 90_000 })
    expect(engine.state.value).toMatchObject({ status: 'paused', positionMs: 90_000 })
    await audio.ready(200)
    expect(audio.plays).toHaveLength(0)
    expect(audio.currentTime).toBe(90)
    engine.play()
    await settled()
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 90_000 })
  })

  test('startMs holds until the metadata is there, and is where playing starts', async () => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true, startMs: 60_000 })
    audio.emit('timeupdate')
    expect(engine.state.value.positionMs).toBe(60_000)
    audio.metadata(200)
    expect(audio.currentTime).toBe(60)
    audio.canPlay()
    await settled()
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 60_000 })
  })

  test('a start position the browser drops at first is set again when it can play', () => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true, startMs: 60_000 })
    const lost = vi.spyOn(audio, 'currentTime', 'set').mockImplementation(() => undefined)
    audio.metadata(200)
    lost.mockRestore()
    expect(engine.state.value.positionMs).toBe(60_000)
    audio.canPlay()
    expect(audio.currentTime).toBe(60)
  })

  test('a new load starts from the beginning with no length of the old one', async () => {
    const { engine, playing } = setup()
    await playing(1)
    engine.load(source(2), { autoplay: true })
    expect(engine.state.value).toEqual({
      rowKey: 'row2', status: 'loading', positionMs: 0, durationMs: 0,
    })
  })

  test.each([NaN, Infinity])('a length of %s is reported as unknown, and it plays', async (length) => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true, startMs: 5000 })
    audio.metadata(length)
    audio.canPlay()
    await settled()
    expect(engine.state.value).toMatchObject({ durationMs: 0, status: 'playing', positionMs: 5000 })
    engine.seek(20_000)
    expect(engine.state.value.positionMs).toBe(20_000)
  })

  test.each([NaN, Infinity, -5])('a start position of %s is the beginning', async (startMs) => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true, startMs })
    await audio.ready(200)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 0 })
  })

  test('an effect that calls the engine does not depend on the state', () => {
    const { engine } = setup()
    let runs = 0
    const stop = effect(() => {
      runs++
      engine.load(source(1), { autoplay: true })
      engine.pause()
      engine.seek(1000)
      engine.play()
    })
    expect(runs).toBe(1)
    stop()
  })
})

describe('play and pause', () => {
  test('pausing and playing again keeps the position', async () => {
    const { audio, engine, status, playing } = setup()
    await playing()
    audio.advance(9)
    engine.pause()
    expect(audio.paused).toBe(true)
    expect(engine.state.value).toMatchObject({ status: 'paused', positionMs: 10_000 })
    engine.play()
    await settled()
    expect(status()).toBe('playing')
    expect(engine.state.value.positionMs).toBe(10_000)
  })

  test('pausing while loading stays paused when the data arrives', async () => {
    const { audio, engine, status, wait } = setup()
    engine.load(source(1), { autoplay: true })
    engine.pause()
    expect(status()).toBe('paused')
    await audio.ready(200)
    await wait(30)
    expect(status()).toBe('paused')
    expect(audio.paused).toBe(true)
    expect(audio.loads).toHaveLength(1)
  })

  test('play() refused by the browser gives paused, and a tap plays', async () => {
    const { audio, engine, status } = setup()
    audio.refusePlay = true
    engine.load(source(1), { autoplay: true })
    await settled()
    expect(status()).toBe('paused')
    audio.refusePlay = false
    engine.play()
    await audio.ready(200)
    expect(status()).toBe('playing')
  })

  test('play() cut short by a newer load is not a failure', async () => {
    const { audio, engine, status } = setup()
    engine.load(source(1), { autoplay: true })
    engine.load(source(2), { autoplay: true })
    await settled()
    expect(status()).toBe('loading')
    await audio.ready(200)
    expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'playing' })
  })

  test('a refusal that belongs to an older load is ignored', async () => {
    const { audio, engine, status } = setup()
    audio.refusePlay = true
    engine.load(source(1), { autoplay: true })
    audio.refusePlay = false
    engine.load(source(2), { autoplay: true })
    await settled()
    expect(status()).toBe('loading')
  })

  test('pause and play in quick succession plays', async () => {
    const { audio, engine, status } = setup()
    engine.load(source(1), { autoplay: true })
    engine.pause()
    engine.play()
    await settled()
    expect(status()).toBe('loading')
    await audio.ready(200)
    expect(status()).toBe('playing')
  })

  test('an AbortError is never taken for a refusal', async () => {
    const { audio, engine, status } = setup()
    vi.spyOn(audio, 'play').mockRejectedValue(new DOMException('Interrupted', 'AbortError'))
    engine.load(source(1), { autoplay: true })
    await settled()
    expect(status()).toBe('loading')
  })

  test('a pause by the browser is shown, and its own resume too', async () => {
    const { audio, status, playing, wait } = setup()
    await playing()
    audio.interrupt()
    expect(status()).toBe('paused')
    await wait(30)
    expect(status()).toBe('paused')
    expect(audio.loads).toHaveLength(1)
    audio.paused = false
    audio.emit('playing')
    expect(status()).toBe('playing')
  })
})

describe('seeking', () => {
  test('moves the position at once', async () => {
    const { audio, engine, playing } = setup()
    await playing()
    engine.seek(120_000)
    expect(audio.currentTime).toBe(120)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 120_000 })
    engine.seek(-5)
    expect(audio.currentTime).toBe(0)
    audio.advance(3)
    engine.seek(NaN)
    engine.seek(Infinity)
    expect(audio.currentTime).toBe(3)
  })

  test('while loading it replaces the start position', async () => {
    const { audio, engine } = setup()
    engine.load(source(1), { autoplay: true, startMs: 10_000 })
    engine.seek(70_000)
    expect(engine.state.value.positionMs).toBe(70_000)
    await audio.ready(200)
    expect(audio.currentTime).toBe(70)
  })

  test.each(['playing', 'paused', 'loading'])(
    'past the end while %s stops just before it, so the end is still heard',
    async (when) => {
      const { audio, engine, advanced, ends, playing } = setup()
      if (when === 'loading') {
        engine.load(source(1), { autoplay: true })
        engine.seek(999_000)
        await audio.ready(200)
      } else {
        await playing()
        if (when === 'paused') engine.pause()
        engine.seek(999_000)
      }
      await settled()
      expect(audio.currentTime).toBeGreaterThan(199)
      expect(audio.currentTime).toBeLessThan(200)
      expect(engine.state.value.positionMs).toBeLessThan(200_000)
      expect(engine.state.value.rowKey).toBe('row1')
      expect([...advanced, ends()]).toEqual([0])
    },
  )

  test('away from the end beats an "ended" that was already on its way', async () => {
    const { audio, engine, advanced, playing } = setup()
    await playing()
    engine.setNext(source(2))
    audio.advance(199)
    engine.seek(10_000)
    audio.emit('ended')
    expect(advanced).toEqual([])
    expect(engine.state.value).toMatchObject({ rowKey: 'row1', positionMs: 10_000 })
  })
})

describe('the end of a track', () => {
  test('changes the source and plays inside the "ended" handler', async () => {
    const { audio, engine, advanced, ends, playing } = setup()
    await playing()
    engine.setNext(source(2))
    audio.finish()
    // Nothing was awaited since the event.
    expect(audio.src).toBe(url(2))
    expect(audio.plays.at(-1)).toEqual({ src: url(2), during: 'ended' })
    expect(advanced).toEqual(['row2'])
    expect(ends()).toBe(0)
    expect(engine.state.value).toEqual({
      rowKey: 'row2', status: 'loading', positionMs: 0, durationMs: 0,
    })
    await audio.ready(100)
    expect(engine.state.value).toMatchObject({ status: 'playing', durationMs: 100_000 })
  })

  test('plays the next one before anybody is told', async () => {
    const { audio, engine, playing } = setup()
    await playing()
    engine.setNext(source(2))
    const seen: (string | null)[] = []
    const stop = effect(() => {
      if (engine.state.value.rowKey === 'row2') seen.push(audio.plays.at(-1)!.src)
    })
    audio.finish()
    expect(seen[0]).toBe(url(2))
    stop()
  })

  test('does not show a pause between two tracks', async () => {
    const { audio, engine, playing } = setup()
    await playing()
    engine.setNext(source(2))
    const seen: string[] = []
    const stop = effect(() => void seen.push(engine.state.value.status))
    audio.finish()
    await audio.ready(200)
    stop()
    expect(new Set(seen)).toEqual(new Set(['playing', 'loading']))
  })

  test('without a next one calls onEnd once, and is idle', async () => {
    const { audio, engine, advanced, ends, playing, wait } = setup()
    await playing()
    audio.finish()
    audio.emit('ended')
    await wait(60)
    expect(ends()).toBe(1)
    expect(advanced).toEqual([])
    expect(engine.state.value).toMatchObject({ rowKey: null, status: 'idle' })
  })

  test('a next one that was taken back is not played', async () => {
    const { audio, engine, ends, playing } = setup()
    await playing()
    engine.setNext(source(2))
    engine.setNext(null)
    audio.finish()
    expect(ends()).toBe(1)
    expect(audio.src).toBe(url(1))
  })

  test('the same track can follow itself', async () => {
    const { audio, engine, advanced, playing } = setup()
    await playing()
    engine.setNext(source(1))
    audio.finish()
    expect(advanced).toEqual(['row1'])
    expect(audio.loads).toEqual([url(1), url(1)])
    expect(audio.paused).toBe(false)
  })

  test('refused play() after a change is paused on the new track', async () => {
    const { audio, engine, playing } = setup()
    await playing()
    engine.setNext(source(2))
    audio.refusePlay = true
    audio.finish()
    await settled()
    expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'paused' })
  })

  test('paused at the very end, it goes on only after play()', async () => {
    const { audio, engine, advanced, playing } = setup()
    await playing()
    engine.setNext(source(2))
    audio.advance(199)
    engine.pause()
    audio.emit('ended')
    expect(advanced).toEqual([])
    expect(engine.state.value).toMatchObject({ rowKey: 'row1', status: 'paused' })
    engine.play()
    expect(advanced).toEqual(['row2'])
    expect(audio.plays.at(-1)!.src).toBe(url(2))
  })
})

describe('the next track held in memory', () => {
  test('is played from memory, also with the network gone', async () => {
    const { audio, advanced, withNextHeld, live } = setup()
    await withNextHeld()
    audio.finish()
    expect(audio.src).toBe('blob:1')
    expect(advanced).toEqual(['row2'])
    expect(live).toEqual(new Set(['blob:1']))
  })

  test('is not downloaded before the current one plays with enough in hand', async () => {
    const { audio, engine, requests, listen, playing } = setup()
    engine.load(source(1), { autoplay: true })
    engine.setNext(source(2))
    audio.buffer(200)
    expect(requests).toHaveLength(0)
    await playing(1)
    engine.setNext(source(2))
    audio.buffer(12)
    await listen(2)
    expect(requests).toHaveLength(0)
    audio.buffer(200)
    await listen(1)
    expect(requests.map((r) => r.url)).toEqual([url(2)])
  })

  test('is downloaded, after a copy of the current one, when the browser has stopped fetching', async () => {
    const { audio, engine, answers, live, requests, listen, playing } = setup()
    answers.set(url(1), () => new Response('song'))
    await playing()
    engine.setNext(source(2))
    audio.buffer(20)
    await listen(1)
    expect(requests).toHaveLength(0)
    audio.suspend()
    await listen(1)
    await vi.waitFor(() => expect(live.size).toBe(1))
    await listen(1)
    expect(requests.map((r) => r.url)).toEqual([url(1), url(2)])
  })

  test('is not downloaded while paused', async () => {
    const { audio, engine, requests, playing, wait } = setup()
    await playing()
    engine.pause()
    engine.setNext(source(2))
    audio.buffer(200)
    await wait(30)
    expect(requests).toHaveLength(0)
  })

  test('makes way when the current one runs dry, and has no copy', async () => {
    const { audio, engine, answers, requests, listen, playing, wait } = setup()
    answers.set(url(1), () => new Response(null, { status: 404 }))
    await playing()
    engine.setNext(source(2))
    audio.buffer(40)
    await listen(2)
    expect(requests.map((r) => r.url)).toEqual([url(1), url(2)])
    audio.starve()
    await wait(3)
    expect(requests[1]!.signal.aborted).toBe(true)
  })

  test('not finished in time, it plays from the network', async () => {
    const { audio, engine, requests, listen, playing } = setup()
    await playing()
    engine.setNext(source(2))
    audio.buffer(200)
    await listen(1)
    audio.finish()
    expect(audio.src).toBe(url(2))
    expect(requests[0]!.signal.aborted).toBe(true)
  })

  test('a failed download is quiet and made again, and until then it plays from the network', async () => {
    const { audio, engine, answers, requests, listen, playing, status } = setup()
    answers.set(url(2), () => new TypeError('Failed to fetch'))
    await playing()
    engine.setNext(source(2))
    audio.buffer(200)
    await listen(3)
    expect(requests).toHaveLength(2)
    expect(status()).toBe('playing')
    audio.finish()
    expect(audio.src).toBe(url(2))
  })

  test('is used when it is loaded by hand', async () => {
    const { audio, engine, withNextHeld } = setup()
    await withNextHeld()
    engine.load(source(2), { autoplay: true })
    expect(audio.src).toBe('blob:1')
  })

  test('is dropped when another row is loaded, but not when the same row is', async () => {
    const { audio, engine, ends, live, withNextHeld } = setup()
    await withNextHeld()
    // The same row again, as after a file that could not be decoded.
    engine.load(source(1, { url: '/api/stream/1/aac-160' }), { autoplay: true })
    expect(live.size).toBe(1)
    engine.load(source(3), { autoplay: true })
    expect(live.size).toBe(0)
    await audio.ready(100)
    audio.finish()
    expect(ends()).toBe(1)
  })

  test('is released only after the element has moved on', async () => {
    const { audio, engine, live, withNextHeld } = setup()
    await withNextHeld()
    audio.finish()
    await audio.ready(100)
    engine.load(source(3), { autoplay: true })
    expect(audio.src).toBe(url(3))
    expect(live.size).toBe(1)
    await settled()
    expect(live.size).toBe(0)
  })

  test('leaves no blob URL behind over many tracks', async () => {
    const { audio, engine, answers, live, listen, playing } = setup()
    await playing(1)
    for (let n = 2; n < 8; n++) {
      answers.set(url(n), () => new Response('song'))
      engine.setNext(source(n))
      audio.buffer(200)
      await listen(1)
      await vi.waitFor(() => expect(live).toContain(`blob:${n - 1}`))
      audio.finish()
      await audio.ready(200)
      expect(live).toEqual(new Set([`blob:${n - 1}`]))
    }
    audio.finish()
    engine.load(source(9), { autoplay: false })
    await settled()
    expect(live.size).toBe(0)
  })

  test('a blob the browser cannot open falls back to the network at once', async () => {
    const { audio, engine, live, undecodable, withNextHeld } = setup()
    await withNextHeld()
    audio.finish()
    audio.fail(MEDIA_ERROR.unsupported)
    expect(audio.src).toBe(url(2))
    expect(audio.paused).toBe(false)
    expect(undecodable).toEqual([])
    await settled()
    expect(live.size).toBe(0)
    expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'loading' })
  })

  test('a blob that never starts falls back to the network', async () => {
    const { audio, withNextHeld, wait } = setup()
    await withNextHeld()
    audio.finish()
    expect(audio.src).toBe('blob:1')
    await wait(14)
    expect(audio.src).toBe(url(2))
    expect(audio.paused).toBe(false)
  })
})

describe('a copy of the track that is streamed', () => {
  /** Track 1 is heard from the network, and its copy is in memory. */
  const withCopy = async () => {
    const all = setup()
    all.answers.set(url(1), () => new Response('song'))
    all.engine.setNext(null)
    await all.playing()
    all.audio.buffer(60)
    await all.listen(1)
    await vi.waitFor(() => expect(all.live.size).toBe(1))
    return all
  }

  test('is made before the next one is downloaded', async () => {
    const { audio, answers, engine, listen, live, playing, requests } = setup()
    answers.set(url(1), () => new Response('song'))
    engine.load(source(1), { autoplay: true })
    engine.setNext(source(2))
    await playing()
    audio.buffer(20)
    await listen(2)
    expect(requests).toHaveLength(0)
    audio.buffer(60)
    await listen(1)
    await vi.waitFor(() => expect(live.size).toBe(1))
    await listen(1)
    expect(requests.map((r) => r.url)).toEqual([url(1), url(2)])
  })

  test('is not made when the browser has the rest, or when the track is in memory already', async () => {
    const { audio, engine, listen, requests, withNextHeld } = setup()
    await withNextHeld()
    expect(requests.map((r) => r.url)).toEqual([url(2)])
    audio.finish()
    engine.setNext(source(3))
    await audio.ready(200)
    await listen(1)
    expect(requests.map((r) => r.url)).toEqual([url(2), url(3)])
  })

  test('takes over at once when the network fails', async () => {
    const { audio, engine, status } = await withCopy()
    audio.advance(40)
    const { positionMs } = engine.state.value
    audio.fail(MEDIA_ERROR.network)
    expect(audio.src).toBe('blob:1')
    expect(audio.paused).toBe(false)
    await audio.ready(200)
    audio.advance(1)
    expect(status()).toBe('playing')
    expect(engine.state.value.positionMs).toBe(positionMs + 1000)
  })

  test('takes over when the sound stops without an error', async () => {
    const { audio, wait } = await withCopy()
    audio.starve()
    await wait(2)
    expect(audio.src).toBe('blob:1')
  })

  test('is not used again when the browser cannot play it either', async () => {
    const { audio, undecodable } = await withCopy()
    audio.fail(MEDIA_ERROR.network)
    audio.fail(MEDIA_ERROR.unsupported)
    expect(audio.src).toBe(url(1))
    expect(undecodable).toEqual([])
  })

  test('takes over when it arrives after the network has failed', async () => {
    const { audio, engine, answers, live, playing, listen, wait } = setup()
    let send!: ReadableStreamDefaultController<Uint8Array>
    answers.set(url(1), () => new Response(new ReadableStream<Uint8Array>({ start: (c) => void (send = c) })))
    await playing()
    audio.buffer(60)
    await listen(1)
    audio.fail(MEDIA_ERROR.network)
    send.enqueue(new Uint8Array(4))
    send.close()
    await vi.waitFor(() => expect(live.size).toBe(1))
    expect(audio.src).toBe('blob:1')
    // The try that was planned is off.
    await wait(5)
    expect(audio.loads).toHaveLength(2)
    expect(engine.state.value.positionMs).toBe(2000)
  })

  test('does not wake a track that was given up', async () => {
    const { audio, answers, live, playing, listen, status } = setup()
    let send!: ReadableStreamDefaultController<Uint8Array>
    answers.set(url(1), () => new Response(new ReadableStream<Uint8Array>({ start: (c) => void (send = c) })))
    await playing()
    audio.buffer(60)
    await listen(1)
    // The question about the cause is refused.
    answers.set(url(1), () => new Response(null, { status: 404 }))
    audio.fail(MEDIA_ERROR.unsupported)
    await settled()
    expect(status()).toBe('failed')
    send.enqueue(new Uint8Array(4))
    send.close()
    await vi.waitFor(() => expect(live.size).toBe(1))
    expect(audio.loads).toHaveLength(1)
  })

  test('is let go with its track', async () => {
    const { engine, live } = await withCopy()
    engine.load(source(2), { autoplay: false })
    await settled()
    expect(live.size).toBe(0)
  })

  test('is let go when the last track ends', async () => {
    const { audio, live } = await withCopy()
    audio.finish()
    await settled()
    expect(live.size).toBe(0)
  })
})

describe('network trouble', () => {
  /** Every attempt fails, for this long. */
  const outage = async ({ audio, wait }: ReturnType<typeof setup>, seconds: number) => {
    for (let t = 0; t < seconds; t++) {
      if (!audio.error) audio.fail(MEDIA_ERROR.network)
      await wait(1)
    }
  }

  test('retries at the same position after 1, 2, 4, 8, and 15 seconds, and goes on every 15', async () => {
    const { audio, engine, status, playing, wait } = setup()
    await playing()
    audio.advance(41)
    audio.fail(MEDIA_ERROR.network)
    expect(status()).toBe('stalled')
    for (const [index, delay] of [1, 2, 4, 8, 15, 15, 15, 15].entries()) {
      await wait(delay - 0.01)
      expect(audio.loads).toHaveLength(1 + index)
      await wait(0.01)
      expect(audio.loads).toHaveLength(2 + index)
      expect(audio.src).toBe(url(1))
      audio.metadata(200)
      expect(audio.currentTime).toBe(42)
      expect(engine.state.value.positionMs).toBe(42_000)
      audio.fail(MEDIA_ERROR.network)
    }
    expect(status()).toBe('stalled')
  })

  test('music goes on by itself when a dead spot of three minutes is over', async () => {
    const all = setup()
    const { audio, engine, playing, wait } = all
    await playing()
    audio.advance(41)
    await outage(all, 180)
    while (audio.error) await wait(1)
    await audio.ready(200)
    audio.advance(1)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 43_000 })
  })

  test('gives up 10 minutes after the last sound', async () => {
    const all = setup()
    const { audio, engine, status, playing, wait } = all
    await playing()
    audio.advance(41)
    await outage(all, 570)
    expect(status()).toBe('stalled')
    await outage(all, 45)
    expect(engine.state.value).toMatchObject({ status: 'failed', positionMs: 42_000 })
    const loads = audio.loads.length
    await wait(60)
    expect(audio.loads).toHaveLength(loads)
  })

  test.each(['a timer', 'online', 'retryNow'])(
    'a page that slept for an hour stays silent, although %s wakes it',
    async (what) => {
      const { audio, engine, network, status, playing, wait } = setup()
      await playing()
      audio.fail(MEDIA_ERROR.network)
      // The clock goes on, and the timers of the page do not.
      vi.setSystemTime(Date.now() + 3_600_000)
      if (what === 'a timer') await wait(1)
      else if (what === 'online') network.dispatchEvent(new Event('online'))
      else engine.retryNow()
      expect(status()).toBe('failed')
      expect(audio.loads).toHaveLength(1)
    },
  )

  test('retryNow() does not wait for the delay, and leaves a track alone that plays or is paused', async () => {
    const { audio, engine, playing, wait } = setup()
    engine.retryNow()
    await playing()
    engine.retryNow()
    expect(audio.loads).toHaveLength(1)
    for (const delay of [1, 2, 4]) {
      audio.fail(MEDIA_ERROR.network)
      await wait(delay)
    }
    audio.fail(MEDIA_ERROR.network)
    engine.retryNow()
    expect(audio.loads).toHaveLength(5)
    audio.fail(MEDIA_ERROR.network)
    engine.pause()
    engine.retryNow()
    expect(audio.loads).toHaveLength(5)
  })

  test('play() after a failure tries again at the same position', async () => {
    const all = setup()
    const { audio, engine, status, playing } = all
    await playing()
    audio.advance(41)
    await outage(all, 620)
    expect(status()).toBe('failed')
    engine.play()
    expect(status()).toBe('loading')
    audio.fail(MEDIA_ERROR.network)
    // It has ten minutes again.
    expect(status()).toBe('loading')
    await outage(all, 30)
    while (audio.error) await all.wait(1)
    await audio.ready(200)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 42_000 })
  })

  test('the delays start over once it has played for a while', async () => {
    const { audio, listen, playing, wait } = setup()
    await playing()
    audio.fail(MEDIA_ERROR.network)
    await wait(1)
    audio.fail(MEDIA_ERROR.network)
    await wait(2)
    await audio.ready(200)
    await listen(10)
    const loads = audio.loads.length
    audio.fail(MEDIA_ERROR.network)
    await wait(1)
    expect(audio.loads).toHaveLength(loads + 1)
  })

  test('coming back online retries at once', async () => {
    const { audio, network, playing, wait } = setup()
    await playing()
    for (const delay of [1, 2, 4]) {
      audio.fail(MEDIA_ERROR.network)
      await wait(delay)
    }
    audio.fail(MEDIA_ERROR.network)
    const loads = audio.loads.length
    network.dispatchEvent(new Event('online'))
    expect(audio.loads).toHaveLength(loads + 1)
    // The delay that was running is gone, and the next failure starts with the first one.
    await wait(8)
    expect(audio.loads).toHaveLength(loads + 1)
    audio.fail(MEDIA_ERROR.network)
    await wait(1)
    expect(audio.loads).toHaveLength(loads + 2)
  })

  test('coming back online leaves a track alone that plays or is paused', async () => {
    const { audio, engine, network, playing } = setup()
    network.dispatchEvent(new Event('online'))
    await playing()
    network.dispatchEvent(new Event('online'))
    engine.pause()
    network.dispatchEvent(new Event('online'))
    expect(audio.loads).toHaveLength(1)
  })

  test('coming back online opens a stalled track again', async () => {
    const { audio, network, status, playing, wait } = setup()
    await playing()
    audio.starve()
    await wait(3)
    expect(status()).toBe('stalled')
    network.dispatchEvent(new Event('online'))
    expect(audio.loads).toHaveLength(2)
  })

  test('pausing stops the retries, and play() goes on at the same position', async () => {
    const { audio, engine, status, playing, wait } = setup()
    await playing()
    audio.advance(41)
    audio.fail(MEDIA_ERROR.network)
    engine.pause()
    expect(status()).toBe('paused')
    await wait(60)
    expect(audio.loads).toHaveLength(1)
    engine.seek(50_000)
    engine.play()
    await audio.ready(200)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 50_000 })
  })

  test('two errors for one failure give one retry', async () => {
    const { audio, playing, wait } = setup()
    await playing()
    audio.fail(MEDIA_ERROR.network)
    audio.fail(MEDIA_ERROR.network)
    await wait(1)
    await audio.ready(200)
    audio.advance(1)
    await wait(1.4)
    expect(audio.loads).toHaveLength(2)
  })

  test('a failure while paused waits for play()', async () => {
    const { audio, engine, status, wait } = setup()
    engine.load(source(1), { autoplay: false, startMs: 30_000 })
    audio.fail(MEDIA_ERROR.network)
    await wait(60)
    expect(status()).toBe('paused')
    expect(audio.loads).toHaveLength(1)
    let runs = 0
    const stop = effect(() => {
      runs++
      engine.play()
    })
    await audio.ready(200)
    expect(engine.state.value).toMatchObject({ status: 'playing', positionMs: 30_000 })
    expect(runs).toBe(1)
    stop()
  })

  test('a new load ends the retries of the old one', async () => {
    const { audio, engine, playing, wait } = setup()
    await playing()
    audio.fail(MEDIA_ERROR.network)
    engine.load(source(2), { autoplay: false })
    await wait(60)
    expect(audio.loads).toEqual([url(1), url(2)])
  })

  test('a source that cannot be opened with no network is retried, not called undecodable', async () => {
    const { audio, engine, answers, undecodable, requests, wait, status } = setup()
    answers.set(url(1), () => new TypeError('Failed to fetch'))
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.unsupported)
    await settled()
    expect(requests[0]!.headers.get('Range')).toBe('bytes=0-0')
    expect(requests[0]!.headers.get('X-Requested-With')).toBe('XMLHttpRequest')
    expect(undecodable).toEqual([])
    expect(status()).toBe('loading')
    await wait(1)
    expect(audio.loads).toHaveLength(2)
  })

  test('a question to the server that gets no answer counts as no network', async () => {
    const { audio, engine, undecodable, wait } = setup()
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.unsupported)
    await wait(12)
    expect(undecodable).toEqual([])
    expect(audio.loads).toHaveLength(2)
  })

  test.each([502, 429])('an answer of %s is retried', async (code) => {
    const { audio, engine, answers, wait } = setup()
    answers.set(url(1), () => new Response(null, { status: code }))
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.unsupported)
    await wait(1)
    expect(audio.loads).toHaveLength(2)
  })

  test.each([404, 401])('an answer of %s fails at once', async (code) => {
    const { audio, engine, answers, undecodable, status, wait } = setup()
    answers.set(url(1), () => new Response(null, { status: code }))
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.unsupported)
    await settled()
    expect(status()).toBe('failed')
    await wait(60)
    expect(audio.loads).toHaveLength(1)
    expect(undecodable).toEqual([])
  })
})

describe('a file the browser cannot decode', () => {
  test.each([MEDIA_ERROR.decode, MEDIA_ERROR.unsupported])(
    'is reported once and not retried (error %i)',
    async (code) => {
      const { audio, engine, answers, undecodable, status, wait } = setup()
      answers.set(url(1), () => new Response('s', { status: 206 }))
      engine.load(source(1), { autoplay: true })
      audio.fail(code)
      audio.fail(code)
      await settled()
      expect(undecodable).toEqual([source(1)])
      expect(status()).toBe('failed')
      await wait(60)
      expect(undecodable).toHaveLength(1)
      expect(audio.loads).toHaveLength(1)
    },
  )

  test('a decode error of a blob needs no question to the server', async () => {
    const { audio, requests, undecodable, withNextHeld } = setup()
    await withNextHeld()
    audio.finish()
    const asked = requests.length
    audio.fail(MEDIA_ERROR.decode)
    expect(undecodable).toEqual([source(2)])
    expect(requests).toHaveLength(asked)
  })

  test('a load from the callback wins', async () => {
    const { audio, engine, answers } = setup()
    answers.set(url(1), () => new Response('s', { status: 206 }))
    engine.onUndecodable(() => {
      engine.load(source(1, { url: '/api/stream/1/aac-160' }), { autoplay: true })
    })
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.decode)
    await settled()
    expect(audio.src).toBe('/api/stream/1/aac-160')
    expect(engine.state.value.status).toBe('loading')
  })

  test('an answer that comes after a new load is ignored', async () => {
    const { audio, engine, answers, undecodable, status } = setup()
    answers.set(url(1), () => new Response('s', { status: 206 }))
    engine.load(source(1), { autoplay: true })
    audio.fail(MEDIA_ERROR.unsupported)
    engine.load(source(2), { autoplay: true })
    await settled()
    expect(undecodable).toEqual([])
    expect(status()).toBe('loading')
  })
})

describe('running out of data', () => {
  test('"waiting" and "stalled" change nothing while the position moves', async () => {
    const { audio, listen, playing, status } = setup()
    await playing()
    for (let i = 0; i < 10; i++) {
      audio.emit('waiting')
      audio.emit('stalled')
      expect(status()).toBe('playing')
      await listen(1)
      expect(status()).toBe('playing')
    }
  })

  test('is shown when the position stops, with no event, and goes away when it moves', async () => {
    const { audio, playing, status, wait } = setup()
    await playing()
    await wait(3)
    expect(status()).toBe('stalled')
    audio.advance(0.3)
    expect(status()).toBe('playing')
  })

  test('goes away only when the position moves, not at a "playing" event or in a seek', async () => {
    const { audio, playing, status, wait } = setup()
    await playing()
    audio.starve()
    await wait(3)
    audio.emit('playing')
    expect(status()).toBe('stalled')
    audio.seeking = true
    audio.advance(0.1)
    expect(status()).toBe('stalled')
    audio.seeking = false
    audio.advance(0.1)
    expect(status()).toBe('playing')
  })

  test('is not shown when the position moves and no event says so', async () => {
    const { audio, engine, playing, status, wait } = setup()
    await playing()
    const time = vi.spyOn(audio, 'currentTime', 'get')
    for (let t = 2; t < 6; t += 0.5) {
      time.mockReturnValue(t)
      await wait(0.5)
      expect(status()).toBe('playing')
    }
    expect(engine.state.value.positionMs).toBe(5500)
  })

  test('is not shown while paused', async () => {
    const { engine, playing, status, wait } = setup()
    await playing()
    engine.pause()
    await wait(30)
    expect(status()).toBe('paused')
  })

  test('for long enough with nothing arriving counts as a network failure', async () => {
    const { audio, playing, wait } = setup()
    await playing()
    audio.advance(29)
    audio.starve()
    await wait(8)
    expect(audio.loads).toHaveLength(1)
    await wait(6)
    expect(audio.loads).toHaveLength(2)
    audio.metadata(200)
    expect(audio.currentTime).toBe(30)
  })

  test('with nothing arriving since long before the sound stopped, it does not wait for more', async () => {
    const { audio, listen, playing, wait } = setup()
    await playing()
    audio.buffer(20)
    await listen(19)
    audio.starve()
    await wait(3)
    expect(audio.loads).toHaveLength(2)
  })

  test('a track in memory that stands still gets the usual time', async () => {
    const { audio, listen, wait, withNextHeld } = setup()
    await withNextHeld()
    audio.finish()
    await audio.ready(200)
    await listen(30)
    audio.starve()
    await wait(8)
    expect(audio.src).toBe('blob:1')
  })

  test('while data still arrives, it waits', async () => {
    const { audio, engine, playing, status, wait } = setup()
    await playing()
    audio.starve()
    for (let i = 0; i < 10; i++) {
      await wait(5)
      audio.emit('progress')
    }
    expect(audio.loads).toHaveLength(1)
    expect(status()).toBe('stalled')
    engine.load(source(2), { autoplay: true })
    for (let i = 0; i < 10; i++) {
      await wait(5)
      audio.emit('progress')
    }
    expect(audio.loads).toHaveLength(2)
    expect(status()).toBe('loading')
  })

  test('loading that never gets an answer is retried', async () => {
    const { audio, engine, wait } = setup()
    engine.load(source(1), { autoplay: true })
    await wait(14)
    expect(audio.loads).toHaveLength(2)
  })
})

test('events of a source that is no longer current are ignored', async () => {
  const { audio, engine, advanced, ends, undecodable, playing } = setup()
  await playing(1)
  engine.load(source(2), { autoplay: true })
  engine.setNext(source(3))
  const before = engine.state.value
  for (const type of ['timeupdate', 'loadedmetadata', 'durationchange', 'canplay', 'playing',
    'pause', 'ended', 'error', 'waiting', 'stalled']) {
    audio.emit(type)
  }
  expect(engine.state.value).toEqual(before)
  expect([...advanced, ends(), ...undecodable]).toEqual([0])
  expect(audio.src).toBe(url(2))
  await audio.ready(50)
  expect(engine.state.value).toMatchObject({ rowKey: 'row2', status: 'playing' })
})

test('timers can be replaced', async () => {
  const audio = new FakeAudio()
  const waiting = new Map<number, { callback: () => void; ms: number }>()
  let id = 0
  const engine = createEngine({
    audio: audio.element,
    timers: {
      setTimeout: (callback, ms) => {
        waiting.set(++id, { callback, ms })
        return id
      },
      clearTimeout: (timer) => void waiting.delete(timer),
    },
  })
  engine.load(source(1), { autoplay: true })
  await audio.ready(200)
  audio.advance(1)
  audio.fail(MEDIA_ERROR.network)
  expect([...waiting.values()].map((timer) => timer.ms)).toEqual([1000])
  ;[...waiting.values()][0]!.callback()
  expect(audio.loads).toHaveLength(2)
  expect(vi.getTimerCount()).toBe(0)
})

test('uses the browser for everything that is not given', async () => {
  const audio = new FakeAudio()
  const asked = vi.fn(() => Promise.resolve(new Response('song')))
  const create = vi.fn(() => 'blob:1')
  const revoke = vi.fn()
  vi.stubGlobal('Audio', function () {
    return audio
  })
  vi.stubGlobal('fetch', asked)
  vi.stubGlobal('URL', { createObjectURL: create, revokeObjectURL: revoke })
  try {
    const engine = createEngine()
    engine.load(source(1), { autoplay: true })
    await audio.ready(200)
    engine.setNext(source(2))
    audio.buffer(200)
    audio.advance(1)
    await vi.advanceTimersByTimeAsync(500)
    expect(asked).toHaveBeenCalledTimes(1)
    await vi.waitFor(() => expect(create).toHaveBeenCalledTimes(1))
    engine.setNext(null)
    expect(revoke).toHaveBeenCalledWith('blob:1')
    audio.fail(MEDIA_ERROR.network)
    window.dispatchEvent(new Event('online'))
    expect(audio.loads).toHaveLength(2)
    engine.pause()
  } finally {
    vi.unstubAllGlobals()
  }
})
