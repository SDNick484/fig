import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { quietClip, startRadioLab, type RadioLabDeps } from './radio'
import html from './radio.html?raw'

let audio: HTMLAudioElement
let play: ReturnType<typeof vi.fn<() => Promise<void>>>
let actions: Map<string, ((details: MediaSessionActionDetails) => void) | null>
let session: NonNullable<RadioLabDeps['mediaSession']>
let pause: ReturnType<typeof vi.fn<() => void>>
let names: number
let silence: { play: ReturnType<typeof vi.fn>; pause: ReturnType<typeof vi.fn>; on: boolean }

const answers: Record<string, () => unknown> = {
  now: () => ({ name: `Test song ${++names}` }),
  requests: () => [
    { at: 0, file: 'live.mp3', answer: 'whole', range: 'bytes=0-1', status: 200, seconds: 1.5,
      bytes: 7, endedBy: 'device' },
  ],
}

function setup(overrides: Partial<RadioLabDeps> = {}) {
  document.body.replaceChildren()
  const root = document.createElement('main')
  document.body.append(root)
  play = vi.fn(() => Promise.resolve())
  actions = new Map()
  names = 0
  session = {
    metadata: null,
    setActionHandler: (action, handler) => void actions.set(action, handler),
  }
  silence = {
    on: false,
    play: vi.fn(() => {
      silence.on = true
      return Promise.resolve()
    }),
    pause: vi.fn(() => void (silence.on = false)),
  }
  startRadioLab(root, {
    createSilence: () => silence as unknown as HTMLAudioElement,
    createAudio: () => {
      audio = document.createElement('audio')
      audio.play = play
      audio.load = vi.fn<() => void>()
      pause = vi.fn<() => void>(() => void audio.dispatchEvent(new Event('pause')))
      audio.pause = pause
      return audio
    },
    fetch: (url) =>
      Promise.resolve(new Response(JSON.stringify(answers[url.split('/').at(-1) ?? '']?.() ?? {}))),
    perfNow: () => performance.now(),
    dateNow: () => Date.now(),
    mediaSession: session,
    ...overrides,
  })
}

const text = () => document.body.textContent ?? ''
const source = () => audio.getAttribute('src') ?? ''
const emit = (type: string) => audio.dispatchEvent(new Event(type))

function click(name: RegExp | string) {
  const found = [...document.querySelectorAll('button')].find((b) =>
    typeof name === 'string' ? b.textContent === name : name.test(b.textContent ?? ''),
  )
  if (!found) throw new Error(`no button ${String(name)}`)
  found.click()
}

function hide(hidden: boolean) {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => (hidden ? 'hidden' : 'visible'),
  })
  document.dispatchEvent(new Event('visibilitychange'))
}

/** Time passes with sound: the position moves. */
async function sound(seconds: number) {
  for (let i = 0; i < seconds; i++) {
    audio.currentTime += 1
    await vi.advanceTimersByTimeAsync(1000)
  }
}

function open(title: RegExp, overrides: Partial<RadioLabDeps> = {}) {
  setup(overrides)
  click(title)
  click('Start')
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('MediaMetadata', class {
    title: string
    constructor(init: MediaMetadataInit) { this.title = init.title ?? '' }
  })
  localStorage.clear()
  hide(false)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('case 1 plays the four streams one after the other in one player', async () => {
  open(/^Case 1:/)
  const seen: string[] = []
  const first = audio
  for (let i = 0; i < 4; i++) {
    seen.push(source().split('?')[0] ?? '')
    await vi.advanceTimersByTimeAsync(500)
    emit('playing')
    await vi.advanceTimersByTimeAsync(8000)
  }
  expect(seen).toEqual([
    '/api/lab/live/whole/live.mp3', '/api/lab/live/partial/live.mp3',
    '/api/lab/live/whole/live.aac', '/api/lab/live/partial/live.aac',
  ])
  expect(audio).toBe(first)
  expect(text()).toContain('4 of 4 streams played')
  expect(text()).toContain('MP3, no length: played, after 0.5 s')
  expect(source()).toBe('')
})

test('case 1 goes on after a stream that fails or stays silent, and the rest use what worked', async () => {
  open(/^Case 1:/)
  emit('error')
  emit('playing')
  await vi.advanceTimersByTimeAsync(8000)
  await vi.advanceTimersByTimeAsync(15_000)
  emit('ended')
  expect(text()).toContain('1 of 4 streams played')
  expect(text()).toContain('MP3, no length: media error')
  expect(text()).toContain('AAC, no length: no sound after 15 s')
  click('Back to the cases')
  click(/^Case 2:/)
  click('Start')
  expect(source()).toContain('/partial/live.mp3')
  click('End this case')
  click('Back to the cases')
  click(/^Extra:/)
  click('Start')
  expect(source()).toContain('/whole/live.mp3')
})

test('case 1 does not count a stream that begins and then fails', async () => {
  open(/^Case 1:/)
  emit('playing')
  await vi.advanceTimersByTimeAsync(2000)
  emit('error')
  for (let i = 0; i < 3; i++) {
    emit('playing')
    await vi.advanceTimersByTimeAsync(8000)
  }
  expect(text()).toContain('3 of 4 streams played')
  expect(text()).toContain('MP3, no length: began, then media error')
  click('Back to the cases')
  click(/^Case 2:/)
  click('Start')
  expect(source()).toContain('/partial/live.mp3')
})

test('case 1 asks for a tap when the browser wants one, and tries the same stream again', async () => {
  setup()
  play.mockRejectedValueOnce(new DOMException('no', 'NotAllowedError'))
  click(/^Case 1:/)
  click('Start')
  await vi.advanceTimersByTimeAsync(60_000)
  expect(play).toHaveBeenCalledTimes(1)
  click('Tap to go on')
  expect(play).toHaveBeenCalledTimes(2)
  expect(source()).toContain('/whole/live.mp3')
  expect(text()).not.toContain('Tap to go on')
})

test('case 2 ends by itself after five minutes of sound, with the names it fetched while locked', async () => {
  open(/^Case 2:/)
  emit('playing')
  hide(true)
  await sound(100)
  expect(session.metadata?.title).toMatch(/^Test song/)
  await sound(201)
  hide(false)
  expect(text()).toContain('Ran for 5:00, of which 0:00 broken off')
  expect(text()).toContain('Screen locked for 5:00')
  expect(text()).toMatch(/slowest timer took 1\.0 s, names fetched (29|30|31), failed 0/)
  expect(source()).toBe('')
  expect(session.metadata).toBeNull()
})

test('case 2 ends from the player itself when the timers sleep', () => {
  open(/^Case 2:/)
  emit('playing')
  hide(true)
  vi.setSystemTime(Date.now() + 300_000)
  emit('timeupdate')
  expect(text()).toContain('Ran for 5:00')
})

test('says so when the screen was never locked', () => {
  open(/^Case 2:/)
  emit('playing')
  click('End this case')
  expect(text()).toContain('The screen was never locked')
})

test('case 4 joins again inside the event when the stream ends', async () => {
  open(/^Case 4:/)
  expect(source()).toContain('cut=45')
  emit('playing')
  hide(true)
  await sound(45)
  emit('ended')
  // No await: a locked device may not run a timer.
  expect(play).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(700)
  emit('playing')
  hide(false)
  click('End this case')
  expect(text()).toContain('Break, screen locked (the stream ended): back after 0.7 s, screen locked, tries 1')
})

test('case 5 notices the silence, tries ever less often, and at once when the network is back', async () => {
  open(/^Case 5:/)
  emit('playing')
  hide(true)
  await sound(5)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(play).toHaveBeenCalledTimes(2)
  emit('error')
  expect(play).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1000)
  expect(play).toHaveBeenCalledTimes(3)
  emit('error')
  await vi.advanceTimersByTimeAsync(1000)
  expect(play).toHaveBeenCalledTimes(3)
  window.dispatchEvent(new Event('online'))
  expect(play).toHaveBeenCalledTimes(4)
  emit('playing')
  hide(false)
  click('End this case')
  // The silence before it was noticed counts too.
  expect(text()).toMatch(/of which 0:1[23] broken off/)
  expect(text()).toMatch(/no sound for 10 s\): back after 12\.\d s, screen locked, tries 3/)
})

test('case 6 asks for a reserve of 30 seconds, also when it joins again, and plays no silence', () => {
  open(/^Case 6:/)
  expect(source()).toContain('reserve=30')
  emit('playing')
  emit('ended')
  expect(play).toHaveBeenCalledTimes(2)
  expect(source()).toContain('reserve=30')
  expect(silence.play).not.toHaveBeenCalled()
})

test('case 7 plays silence only while the music is gone', async () => {
  open(/^Case 7:/)
  expect(source()).not.toContain('reserve')
  // The tap lets it play later, when nobody taps.
  expect(silence.play).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(0)
  expect(silence.on).toBe(false)
  emit('playing')
  hide(true)
  await sound(3)
  expect(silence.on).toBe(false)
  emit('waiting')
  expect(silence.on).toBe(true)
  emit('playing')
  expect(silence.on).toBe(false)
  emit('error')
  expect(silence.on).toBe(true)
  hide(false)
  click('End this case')
  expect(silence.on).toBe(false)
})

test('a try that still waits for its turn is dropped once the sound is back', async () => {
  open(/^Case 7:/)
  emit('playing')
  hide(true)
  // The first try is at once. It is slow to answer, so a second one gets a time.
  await vi.advanceTimersByTimeAsync(10_000)
  const first = source()
  await vi.advanceTimersByTimeAsync(10_000)
  expect(source()).toBe(first)
  emit('playing')
  await sound(3)
  expect(source()).toBe(first)
  expect(silence.on).toBe(false)
})

test('a pause ends the silence too', async () => {
  open(/^Case 7:/)
  await vi.advanceTimersByTimeAsync(0)
  emit('playing')
  emit('waiting')
  actions.get('pause')?.({ action: 'pause' })
  expect(silence.on).toBe(false)
  emit('waiting')
  expect(silence.on).toBe(false)
})

test('case 8 has both', () => {
  open(/^Case 8:/)
  expect(source()).toContain('reserve=30')
  expect(silence.play).toHaveBeenCalled()
})

test('the clip of silence is long enough to count as music, and is not all zeros', async () => {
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

test('the log says when a hidden page was asleep', async () => {
  open(/^Case 5:/)
  emit('playing')
  hide(true)
  vi.setSystemTime(Date.now() + 42_000)
  await vi.advanceTimersByTimeAsync(1000)
  expect(localStorage.getItem('fig-radio-lab-log'))
    .toMatch(/no timer ran for 4\d\.\d s, screen locked/)
})

test('a break that is still open when the case ends', () => {
  open(/^Case 5:/)
  emit('playing')
  hide(true)
  emit('error')
  hide(false)
  click('End this case')
  expect(text()).toContain('never came back')
})

test('case 3 pauses without giving up the player, and play joins the live program again', async () => {
  open(/^Case 3:/)
  emit('playing')
  hide(true)
  const before = source()
  await sound(3)
  actions.get('pause')?.({ action: 'pause' })
  expect(pause).toHaveBeenCalledTimes(1)
  expect(source()).toBe(before)
  // While it is paused, the server hangs up. That is no break.
  await vi.advanceTimersByTimeAsync(30_000)
  emit('ended')
  expect(play).toHaveBeenCalledTimes(1)
  actions.get('play')?.({ action: 'play' })
  expect(play).toHaveBeenCalledTimes(2)
  expect(source()).not.toBe(before)
  await vi.advanceTimersByTimeAsync(400)
  emit('playing')
  actions.get('nexttrack')?.({ action: 'nexttrack' })
  expect(source()).toContain('/whole/live.aac')
  emit('playing')
  actions.get('previoustrack')?.({ action: 'previoustrack' })
  expect(source()).toContain('/whole/live.mp3')
  hide(false)
  click('End this case')
  expect(text()).toContain('play: sound after 0.4 s, screen locked')
  expect(text()).toContain('nexttrack: sound after 0.0 s')
  expect(text()).toContain('previoustrack: no sound came')
  expect(text()).not.toContain('Break,')
  expect([...actions.values()].every((handler) => handler === null)).toBe(true)
})

test('a pause that the device makes by itself is noted, and is no break', async () => {
  open(/^Case 2:/)
  emit('playing')
  hide(true)
  await sound(2)
  emit('pause')
  await vi.advanceTimersByTimeAsync(30_000)
  expect(play).toHaveBeenCalledTimes(1)
  hide(false)
  click('End this case')
  expect(text()).toContain('Paused by the device at 0:02')
})

test('the report has the results, what was heard, and what the server saw', async () => {
  open(/^Case 2:/)
  emit('playing')
  click('End this case')
  await vi.advanceTimersByTimeAsync(0)
  click('The sound broke or stopped')
  click('Copy results')
  const report = document.querySelector('textarea')?.value ?? ''
  expect(report).toContain('Heard: The sound broke or stopped')
  expect(report).toContain('whole/live.mp3 range=bytes=0-1 status=200 seconds=1.5 bytes=7 ended=device')
  expect(report).toContain(navigator.userAgent)
})

test('says which case was cut short by a closed page', () => {
  open(/^Case 4:/)
  setup()
  expect(text()).toContain('Case 4 was still running when the page closed')
})

test('the page loads only its own script and style', () => {
  expect(html).toContain('src="./radio.ts"')
  expect(html).not.toMatch(/<script(?![^>]*src=)|<style|style=|https?:/)
})
