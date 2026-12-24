import { beforeEach, expect, test, vi } from 'vitest'
import { startLab, type LabDeps } from './playback'
import html from './playback.html?raw'

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

interface FakeAudio {
  element: HTMLAudioElement
  play: ReturnType<typeof vi.fn<() => Promise<void>>>
  load: ReturnType<typeof vi.fn<() => void>>
  pause: ReturnType<typeof vi.fn<() => void>>
  emit: (event: string) => void
}

function setup(overrides: Partial<LabDeps> = {}) {
  document.body.replaceChildren()
  const root = document.createElement('main')
  document.body.append(root)
  const audios: FakeAudio[] = []
  const actions = new Map<string, ((details: MediaSessionActionDetails) => void) | null>()
  const clock = { perf: 0, date: Date.UTC(2026, 0, 1) }
  const fetch = vi.fn((url: string) => Promise.resolve(new Response(url.includes('tones') ? 'RIFF' : '{}')))
  let blobs = 0
  const deps: LabDeps = {
    createAudio: () => {
      const element = document.createElement('audio')
      const fake: FakeAudio = {
        element,
        play: vi.fn(() => Promise.resolve()),
        load: vi.fn<() => void>(),
        pause: vi.fn<() => void>(),
        emit: (event) => element.dispatchEvent(new Event(event)),
      }
      element.play = fake.play
      element.load = fake.load
      element.pause = fake.pause
      audios.push(fake)
      return element
    },
    fetch,
    createUrl: () => `blob:test/${++blobs}`,
    revokeUrl: vi.fn(),
    perfNow: () => clock.perf,
    dateNow: () => clock.date,
    mediaSession: {
      metadata: null,
      setActionHandler: (action, handler) => void actions.set(action, handler),
      setPositionState: vi.fn(),
    },
    ...overrides,
  }
  startLab(root, deps)
  const advance = (ms: number) => {
    clock.perf += ms
    clock.date += ms
  }
  return { root, deps, audios, actions, clock, fetch, advance }
}

function button(name: RegExp | string): HTMLButtonElement {
  const found = [...document.querySelectorAll('button')].find((b) =>
    typeof name === 'string' ? b.textContent === name : name.test(b.textContent ?? ''),
  )
  if (!found) throw new Error(`no button ${String(name)}`)
  return found
}

const click = (name: RegExp | string) => button(name).click()
const text = () => document.body.textContent ?? ''
const source = (audio: FakeAudio) => audio.element.getAttribute('src') ?? ''
const logText = () => (localStorage.getItem('fig-lab-log') ?? '')

function hide(hidden: boolean) {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => (hidden ? 'hidden' : 'visible'),
  })
  document.dispatchEvent(new Event('visibilitychange'))
}

beforeEach(() => {
  localStorage.clear()
  hide(false)
})

async function open(title: RegExp, overrides: Partial<LabDeps> = {}) {
  const lab = setup(overrides)
  await flush()
  click(title)
  return lab
}

test('offers the five cases, one at a time, after the tones are ready', async () => {
  const lab = setup()
  expect(button(/^Case 1:/).disabled).toBe(true)
  await flush()
  for (const n of [1, 2, 3, 4, 5]) expect(button(new RegExp(`^Case ${n}:`)).disabled).toBe(false)
  expect(lab.audios).toHaveLength(0)
  click(/^Case 1:/)
  expect(text()).toContain('Lock the screen')
  expect(text()).not.toContain('Case 2:')
  expect(button('Start')).toBeEnabled()
})

test('says so when the tones cannot be made', async () => {
  setup({ fetch: () => Promise.resolve(new Response('{}', { status: 503 })) })
  await flush()
  expect(text()).toContain('The tones could not be loaded')
  expect(button(/^Case 1:/).disabled).toBe(true)
})

test('shows the version, the browser, and whether it runs from the home screen', async () => {
  setup()
  await flush()
  expect(text()).toMatch(/Version \d+/)
  expect(text()).toContain(navigator.userAgent)
  expect(text()).toContain('Home screen app: no')
})

test('case 1 changes the source and plays inside the ended handler', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  expect(audio.play).toHaveBeenCalledTimes(1)
  expect(source(audio)).toContain('/api/lab/tones/low.wav')
  audio.emit('ended')
  // No await: the next one must have started while the event was handled.
  expect(source(audio)).toContain('/api/lab/tones/middle.wav')
  expect(audio.play).toHaveBeenCalledTimes(2)
  audio.emit('ended')
  expect(source(audio)).toContain('/api/lab/tones/high.wav')
  audio.emit('ended')
  expect(audio.play).toHaveBeenCalledTimes(3)
  expect(lab.audios).toHaveLength(1)
  expect(text()).toContain('All 3 tones played')
})

test('measures the gap at each change and warns when the screen was on', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  audio.emit('playing')
  lab.advance(20000)
  hide(true)
  audio.emit('ended')
  lab.advance(120)
  audio.emit('playing')
  lab.advance(20000)
  hide(false)
  audio.emit('ended')
  lab.advance(50)
  audio.emit('playing')
  lab.advance(20000)
  audio.emit('ended')
  expect(text()).toContain('Change 1 to 2: gap 120 ms, screen locked')
  expect(text()).toContain('Change 2 to 3: gap 50 ms, screen on')
  expect(text()).toContain('does not test the lock screen')
})

test('shows a change that was late by the clock, even if the events look quick', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  audio.emit('playing')
  lab.clock.date += 65000 // timers slept, and ended arrived with the unlock
  lab.clock.perf += 20000
  // A browser says pause just before ended.
  Object.defineProperty(audio.element, 'ended', { configurable: true, value: true })
  audio.emit('pause')
  audio.emit('ended')
  Object.defineProperty(audio.element, 'ended', { configurable: true, value: false })
  lab.advance(30)
  audio.emit('playing')
  expect(logText()).toContain('45.0 s late')
})

test('case 2 downloads the next tone and plays it from memory', async () => {
  const lab = await open(/^Case 2:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  expect(lab.fetch.mock.calls.at(-1)?.[0]).toContain('middle.wav')
  await flush()
  audio.emit('ended')
  expect(source(audio)).toMatch(/^blob:/)
  expect(audio.play).toHaveBeenCalledTimes(2)
  expect(lab.fetch.mock.calls.at(-1)?.[0]).toContain('high.wav')
  await flush()
  audio.emit('ended')
  expect(source(audio)).toMatch(/^blob:/)
  audio.emit('ended')
  expect(lab.deps.revokeUrl).toHaveBeenCalledTimes(2)
})

test('case 2 uses the network when the download is not done, and says so', async () => {
  const lab = await open(/^Case 2:/)
  lab.fetch.mockImplementation(() => new Promise<Response>(() => {}))
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  audio.emit('ended')
  expect(source(audio)).toContain('/api/lab/tones/middle.wav')
  expect(logText()).toContain('middle from network')
})

test('case 3 downloads first, then says when to turn on airplane mode', async () => {
  const lab = await open(/^Case 3:/)
  expect(button('Start')).toBeDisabled()
  click('Download')
  await flush()
  expect(text()).toContain('Now turn on airplane mode')
  expect(button('Start')).toBeEnabled()
  lab.fetch.mockClear()
  lab.fetch.mockImplementation(() => Promise.reject(new TypeError('offline')))
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  expect(source(audio)).toMatch(/^blob:/)
  audio.emit('ended')
  expect(source(audio)).toMatch(/^blob:/)
  audio.emit('ended')
  audio.emit('ended')
  await flush()
  expect(lab.fetch.mock.calls.map((call) => call[0])).toEqual(['/api/health'])
  expect(text()).toContain('turn airplane mode off')
})

test('case 3 says when the network was still on', async () => {
  const lab = await open(/^Case 3:/)
  click('Download')
  await flush()
  click('Start')
  await flush()
  for (let i = 0; i < 3; i++) lab.audios[0]?.emit('ended')
  expect(text()).toContain('does not test playing offline')
})

test('case 4 takes turns with two elements, the second one loaded in the tap', async () => {
  const lab = await open(/^Case 4:/)
  click('Start')
  const [first, second] = lab.audios
  if (!first || !second) throw new Error('two elements expected')
  expect(second.load).toHaveBeenCalled()
  expect(second.play).not.toHaveBeenCalled()
  await flush()
  first.emit('ended')
  expect(second.play).toHaveBeenCalledTimes(1)
  expect(source(first)).toContain('high')
  second.emit('ended')
  expect(first.play).toHaveBeenCalledTimes(2)
  first.emit('ended')
  expect(text()).toContain('All 3 tones played')
})

test('case 5 answers the lock screen buttons and logs them', async () => {
  const lab = await open(/^Case 5:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  const act = (action: MediaSessionAction, extra = {}) =>
    lab.actions.get(action)?.({ action, ...extra })
  act('pause')
  expect(audio.pause).toHaveBeenCalled()
  act('play')
  expect(audio.play).toHaveBeenCalledTimes(2)
  act('nexttrack')
  expect(source(audio)).toMatch(/middle|blob:/)
  expect(audio.play).toHaveBeenCalledTimes(3)
  act('seekto', { seekTime: 12 })
  expect(audio.element.currentTime).toBe(12)
  act('previoustrack')
  expect(audio.play).toHaveBeenCalledTimes(4)
  for (const name of ['pause', 'play', 'nexttrack', 'seekto', 'previoustrack']) {
    expect(logText()).toContain(`media session ${name}`)
  }
  for (let i = 0; i < 3; i++) audio.emit('ended')
  expect(text()).toContain('Buttons received: pause, play, nexttrack, seekto, previoustrack')
  expect(lab.actions.get('play')).toBeNull()
})

test('logs both clocks, media events, the position, and page events', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  lab.advance(1234)
  Object.defineProperty(audio.element, 'currentTime', { value: 1.25, writable: true })
  audio.emit('stalled')
  hide(true)
  window.dispatchEvent(new Event('pagehide'))
  window.dispatchEvent(new Event('offline'))
  window.dispatchEvent(new Event('online'))
  await flush()
  click('Stop this case')
  click('Copy results')
  const log = document.querySelector('textarea')?.value ?? ''
  expect(log).toContain('2026-01-01T00:00:01.234Z')
  expect(log).toContain('perf=1234')
  expect(log).toMatch(/A stalled pos=1\.25/)
  for (const event of ['play() ok', 'visibility hidden', 'pagehide', 'offline', 'online']) {
    expect(log).toContain(event)
  }
})

test('a refused play() is logged by name and ends the case', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  const [audio] = lab.audios
  if (!audio) throw new Error('no element')
  audio.play.mockImplementation(() =>
    Promise.reject(new DOMException('no', 'NotAllowedError')),
  )
  audio.emit('ended')
  await flush()
  expect(logText()).toContain('play() refused NotAllowedError')
  expect(text()).toContain('play() was refused (NotAllowedError) at tone 2')
})

test('a stopped case says how far it got', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  lab.audios[0]?.emit('ended')
  click('Stop this case')
  expect(text()).toContain('Stopped during tone 2 of 3')
  click('Back to the cases')
  expect(text()).toContain('Stopped during tone 2 of 3')
})

test('records what the listener heard', async () => {
  const lab = await open(/^Case 1:/)
  click('Start')
  for (let i = 0; i < 3; i++) lab.audios[0]?.emit('ended')
  click('All tones, with a gap')
  expect(logText()).toContain('heard: All tones, with a gap')
})

test('keeps the log when the page is killed and loaded again', async () => {
  await open(/^Case 1:/)
  click('Start')
  setup()
  await flush()
  expect(text()).toContain('was still running when the page closed')
  expect(logText()).toContain('case 1 start')
  click('Copy results')
  expect(document.querySelector('textarea')?.value).toContain('case 1 start')
})

test('copies without a secure context by selecting the text', async () => {
  await open(/^Case 1:/)
  click('Start')
  click('Stop this case')
  click('Copy results')
  const box = document.querySelector('textarea')
  if (!box) throw new Error('no box')
  expect(box.value).toContain('fig playback lab')
  expect(box.value).toContain(navigator.userAgent)
  expect(box.value).toContain('Stopped during tone 1 of 3')
  expect(box.selectionStart).toBe(0)
  expect(box.selectionEnd).toBe(box.value.length)
  expect(text()).toContain('copy the selected text')
})

test('clears the log only on a second tap', async () => {
  await open(/^Case 1:/)
  click('Start')
  click('Stop this case')
  click('Back to the cases')
  click('Clear results')
  expect(logText()).toContain('case 1 start')
  click('Tap again to clear')
  expect(logText()).not.toContain('case 1 start')
})

test('has no inline script or style, which the security policy would block', () => {
  const page = new DOMParser().parseFromString(html, 'text/html')
  expect(page.querySelectorAll('style, [style], script:not([src])')).toHaveLength(0)
  expect(page.querySelector('#lab')).not.toBeNull()
})
