// The radio lab (docs/spec-radio.md, section 4): what a device does with a live stream, also with
// the screen locked. The stream comes from fig itself, so no station is asked for anything.
import { MEDIA_EVENTS, about, copyControls, el, openLog, tap, type Child, type Clock } from './shared'

const VERSION = 2
const LOG_KEY = 'fig-radio-lab-log'
const ANSWER_KEY = 'fig-radio-lab-answer'
// timeupdate and progress fire several times a second, which would bury the rest.
const THROTTLE_MS = 15_000
const TICK_MS = 1000
const NAME_MS = 10_000
const SILENT_MS = 10_000
const START_MS = 15_000
const WAY_MS = 8000
// The waits that songs use, in player/engine.ts. The first try after a break is at once.
const RETRY_MS = [1000, 2000, 4000, 8000, 15_000]
const CUT_SECONDS = 45
const RESERVE_SECONDS = 30
// A hidden page that ran no timer for this long was asleep.
const ASLEEP_MS = 5000
const ACTIONS: MediaSessionAction[] = ['play', 'pause', 'previoustrack', 'nexttrack']

type Answer = 'whole' | 'partial'
type File = 'live.mp3' | 'live.aac'
const FILES: File[] = ['live.mp3', 'live.aac']
const WAYS: { file: File; answer: Answer }[] = [
  { file: 'live.mp3', answer: 'whole' },
  { file: 'live.mp3', answer: 'partial' },
  { file: 'live.aac', answer: 'whole' },
  { file: 'live.aac', answer: 'partial' },
]
const kind = (file: File) => (file === 'live.mp3' ? 'MP3' : 'AAC')
const wayName = (file: File, answer: Answer) =>
  `${kind(file)}, ${answer === 'whole' ? 'no length' : 'made-up length'}`

interface Case {
  id: string
  title: string
  steps: string[]
  heard: string[]
  /** It ends by itself after this much time. Otherwise a tap ends it. */
  minutes?: number
  cut?: boolean
  /** With the kind of answer that case 1 did not choose. */
  other?: boolean
  /** The browser holds half a minute of sound, and a broken stream goes on where it broke. */
  reserve?: boolean
  /** A clip that nobody hears plays while the music is gone. */
  silence?: boolean
}

const HEAR = 'You will hear a tone with a beat every second. It climbs, and starts low again.'
const LOCKED: Pick<Case, 'minutes' | 'steps' | 'heard'> = {
  minutes: 5,
  steps: [
    HEAR,
    'Tap Start, and lock the screen right away.',
    'Look at the lock screen now and then: the song name should change every 10 seconds.',
    'Wait until the sound ends by itself, after 5 minutes. Unlock.',
  ],
  heard: [
    'No breaks, and the name changed',
    'No breaks, but the name stood still',
    'The sound broke or stopped',
  ],
}

const AWAY: Pick<Case, 'steps' | 'heard'> = {
  steps: [
    HEAR,
    'Tap Start, lock the screen, and wait 20 seconds.',
    'Open Control Center on the lock screen. Turn airplane mode on, and check that Wi-Fi is off.',
    'Wait until the sound stops, and 20 seconds more.',
    'Turn airplane mode off. Do not unlock. Wait up to one minute for the sound.',
    'Unlock, wait 10 seconds, and tap End this case.',
  ],
  heard: ['It came back while locked', 'It came back after I unlocked', 'It never came back'],
}

const CASES: Case[] = [
  {
    id: '1',
    title: 'Case 1: which streams play (screen on)',
    steps: [
      HEAR,
      'Tap Start and leave the screen on. Four streams play one after the other, 8 seconds each.',
      'If a button appears, tap it.',
    ],
    heard: ['Four streams', 'Three streams', 'Two streams', 'One stream', 'Nothing'],
  },
  { id: '2', title: 'Case 2: five minutes with the screen locked', ...LOCKED },
  {
    id: '3',
    title: 'Case 3: lock screen buttons',
    steps: [
      HEAR,
      'Tap Start and lock the screen.',
      'On the lock screen, tap pause. Wait 30 seconds, and tap play.',
      'Tap next, wait until you hear sound, and tap previous.',
      'Pause once more, wait 2 minutes, and tap play.',
      'Unlock, and tap End this case.',
    ],
    heard: ['Every button worked', 'Play did not bring it back', 'Next or previous did not work'],
  },
  {
    id: '4',
    title: 'Case 4: the server ends the stream',
    minutes: 3,
    cut: true,
    steps: [
      HEAR,
      `Tap Start and lock the screen right away. The stream is cut every ${CUT_SECONDS} seconds.`,
      'A short break is expected each time. Listen whether the sound comes back.',
      'After 3 minutes the case ends by itself. Unlock.',
    ],
    heard: ['It came back each time', 'It came back once or twice', 'It never came back'],
  },
  { id: '5', title: 'Case 5: Wi-Fi goes away and comes back', ...AWAY },
  { id: '6', title: 'Case 6: case 5 with 30 seconds in reserve', reserve: true, ...AWAY },
  { id: '7', title: 'Case 7: case 5 with silence during the break', silence: true, ...AWAY },
  { id: '8', title: 'Case 8: case 5 with both', reserve: true, silence: true, ...AWAY },
  { id: '2-other', title: 'Extra: case 2 with the other kind of answer', other: true, ...LOCKED },
]

/**
 * Ten seconds of a tone too low and too faint to hear. Chrome gives a clip of 5 seconds or less no
 * place on the lock screen, and takes what is below -72 dB for no sound. This is at -60 dB.
 */
export function quietClip(): Blob {
  const rate = 8000
  const count = rate * 10
  const wav = new DataView(new ArrayBuffer(44 + count * 2))
  const word = (at: number, letters: string) =>
    [...letters].forEach((letter, i) => wav.setUint8(at + i, letter.charCodeAt(0)))
  word(0, 'RIFF')
  wav.setUint32(4, 36 + count * 2, true)
  word(8, 'WAVEfmt ')
  wav.setUint32(16, 16, true)
  wav.setUint16(20, 1, true)
  wav.setUint16(22, 1, true)
  wav.setUint32(24, rate, true)
  wav.setUint32(28, rate * 2, true)
  wav.setUint16(32, 2, true)
  wav.setUint16(34, 16, true)
  word(36, 'data')
  wav.setUint32(40, count * 2, true)
  for (let i = 0; i < count; i++) {
    wav.setInt16(44 + i * 2, Math.round(33 * Math.sin((2 * Math.PI * 20 * i) / rate)), true)
  }
  return new Blob([wav.buffer], { type: 'audio/wav' })
}

export interface RadioLabDeps extends Clock {
  createAudio: () => HTMLAudioElement
  /** Plays quietClip() over and over. */
  createSilence: () => HTMLAudioElement
  fetch: (url: string, init?: RequestInit) => Promise<Response>
  mediaSession?: {
    metadata: MediaMetadata | null
    setActionHandler: (
      action: MediaSessionAction,
      handler: MediaSessionActionHandler | null,
    ) => void
  }
}

interface Break {
  at: number
  why: string
  hidden: boolean
  tries: number
  back?: { after: number; hidden: boolean }
}

interface Run {
  spec: Case
  audio: HTMLAudioElement
  silence: HTMLAudioElement | undefined
  answer: Answer
  file: File
  /** What the listener asked for. While it is paused, nothing that happens is a break. */
  wanted: 'on' | 'paused'
  begun: number
  /** When there was sound for the first time. */
  sounded: number | null
  breaks: Break[]
  notes: string[]
  /** An action whose sound has not begun yet. */
  asked: { action: string; at: number } | null
  retry: ReturnType<typeof setTimeout> | null
  ticker: ReturnType<typeof setInterval> | null
  ticked: number
  slowestTick: number
  position: number
  moved: number
  named: number
  names: { changed: number; failed: number }
  hiddenSince: number | null
  hiddenMs: number
  abort: AbortController
  done: boolean
}

const minutes = (ms: number) => {
  const seconds = Math.max(0, Math.round(ms / 1000))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}
const isHidden = () => document.visibilityState === 'hidden'
const screen = (hidden: boolean) => (hidden ? 'screen locked' : 'screen on')
const errorName = (error: unknown) =>
  error instanceof Error || error instanceof DOMException ? error.name : 'Error'

let stopListening: AbortController | undefined

export function startRadioLab(root: HTMLElement, deps: RadioLabDeps): void {
  stopListening?.abort()
  stopListening = new AbortController()
  const { signal } = stopListening

  const book = openLog(LOG_KEY, deps)
  const { log, lastResult } = book
  const now = () => deps.dateNow()
  let requests: string[] = []
  let run: Run | undefined
  let status: HTMLElement | undefined

  function chosen(): Answer {
    try {
      return localStorage.getItem(ANSWER_KEY) === 'partial' ? 'partial' : 'whole'
    } catch {
      return 'whole'
    }
  }

  const url = (file: File, answer: Answer, { cut, reserve }: Partial<Case> = {}) =>
    `/api/lab/live/${answer}/${file}?n=${now()}${cut ? `&cut=${CUT_SECONDS}` : ''}` +
    (reserve ? `&reserve=${RESERVE_SECONDS}` : '')

  /** What the server saw, for the report. Fetched ahead: copying cannot wait for an answer. */
  async function readRequests(): Promise<void> {
    try {
      const response = await deps.fetch('/api/lab/live/requests', { cache: 'no-store' })
      if (!response.ok) return
      const seen = (await response.json()) as {
        at: number
        file: string
        answer: string
        range: string | null
        status: number
        seconds: number
        bytes: number
        endedBy: string
      }[]
      requests = seen.map(
        (one) =>
          `${new Date(one.at).toISOString()} ${one.answer}/${one.file} range=${one.range ?? 'none'}` +
          ` status=${one.status} seconds=${one.seconds} bytes=${one.bytes} ended=${one.endedBy}`,
      )
    } catch {
      // The list from before is still there.
    }
  }

  function listen(audio: HTMLAudioElement, id: string, abort: AbortSignal, on: (type: string) => void) {
    const throttled = new Map<string, number>()
    for (const type of MEDIA_EVENTS) {
      audio.addEventListener(
        type,
        () => {
          const last = throttled.get(type)
          const frequent = type === 'timeupdate' || type === 'progress'
          if (!frequent || last === undefined || now() - last >= THROTTLE_MS) {
            throttled.set(type, now())
            const failure = type === 'error' && audio.error ? ` code=${audio.error.code}` : ''
            log(`case ${id} ${type} pos=${audio.currentTime.toFixed(2)}${failure}`)
          }
          on(type)
        },
        { signal: abort },
      )
    }
  }

  function silence(audio: HTMLAudioElement): void {
    audio.pause()
    audio.removeAttribute('src')
    audio.load()
  }

  // Case 1: every way in turn, in one player, which the tap on Start lets play.

  function startWays(spec: Case): void {
    const audio = deps.createAudio()
    const abort = new AbortController()
    const lines: string[] = []
    const works = new Set<string>()
    let at = 0
    let began = 0
    let sounded = false
    let timer: ReturnType<typeof setTimeout> | undefined
    log(`case ${spec.id} start, version ${VERSION}`, { started: spec.id })

    const slot = el('div')
    const end = (headline: string) => {
      clearTimeout(timer)
      abort.abort()
      silence(audio)
      const answer: Answer =
        !works.has('live.mp3 whole') && works.has('live.mp3 partial') ? 'partial' : 'whole'
      try {
        localStorage.setItem(ANSWER_KEY, answer)
      } catch {
        // Not kept. The other cases use the answer without a length.
      }
      report(spec, [headline, ...lines])
    }
    const next = (line: string) => {
      const way = WAYS[at]
      if (!way || abort.signal.aborted) return
      clearTimeout(timer)
      lines.push(`${wayName(way.file, way.answer)}: ${line}`)
      at += 1
      if (at === WAYS.length) end(`${works.size} of ${WAYS.length} streams played`)
      else play()
    }
    const play = () => {
      const way = WAYS[at]
      if (!way) return
      const mine = at
      sounded = false
      began = now()
      say(`Stream ${at + 1} of ${WAYS.length}: ${wayName(way.file, way.answer)}.`)
      log(`case ${spec.id} asks for ${wayName(way.file, way.answer)}`)
      timer = setTimeout(() => next(`no sound after ${START_MS / 1000} s`), START_MS)
      audio.src = url(way.file, way.answer)
      audio.play().catch((error: unknown) => {
        const name = errorName(error)
        log(`case ${spec.id} play() refused ${name}`)
        if (mine !== at || abort.signal.aborted || name !== 'NotAllowedError') return
        // Only a tap helps here, so ask for one and do not blame the stream.
        clearTimeout(timer)
        const go = tap('Tap to go on', () => {
          go.remove()
          play()
        })
        slot.replaceChildren(go)
      })
    }
    listen(audio, spec.id, abort.signal, (type) => {
      const way = WAYS[at]
      if (!way) return
      if (type === 'playing' && !sounded) {
        sounded = true
        clearTimeout(timer)
        const took = ((now() - began) / 1000).toFixed(1)
        const { duration } = audio
        timer = setTimeout(() => {
          works.add(`${way.file} ${way.answer}`)
          next(`played, after ${took} s, length ${duration}`)
        }, WAY_MS)
      } else if (type === 'error' || type === 'ended') {
        const what = type === 'ended' ? 'ended by itself' : `media error ${audio.error?.code ?? ''}`
        next(`${sounded ? 'began, then ' : ''}${what}`.trim())
      }
    })
    showRunning(spec, slot, () => end(`Stopped at stream ${at + 1} of ${WAYS.length}`))
    play()
  }

  // The other cases: one station that is to go on, whatever happens.

  function start(spec: Case): void {
    const best = chosen()
    const other: Answer = best === 'whole' ? 'partial' : 'whole'
    const current: Run = {
      spec,
      audio: deps.createAudio(),
      silence: spec.silence ? deps.createSilence() : undefined,
      answer: spec.other ? other : best,
      file: 'live.mp3',
      wanted: 'on',
      begun: now(),
      sounded: null,
      breaks: [],
      notes: [],
      asked: null,
      retry: null,
      ticker: null,
      ticked: now(),
      slowestTick: 0,
      position: 0,
      moved: now(),
      named: 0,
      names: { changed: 0, failed: 0 },
      hiddenSince: isHidden() ? now() : null,
      hiddenMs: 0,
      abort: new AbortController(),
      done: false,
    }
    run = current
    log(`case ${spec.id} start, version ${VERSION}, ${wayName(current.file, current.answer)}`, {
      started: spec.id,
    })
    listen(current.audio, spec.id, current.abort.signal, (type) => mediaEvent(current, type))
    showRunning(spec, undefined, () => finish(current))
    connectMediaSession(current)
    allowSilence(current)
    join(current)
    current.ticker = setInterval(() => tick(current), TICK_MS)
  }

  // Played once inside the tap, so that the browser lets it play later, when nobody taps.
  function allowSilence(current: Run): void {
    const { silence } = current
    if (!silence) return
    silence.play().then(
      () => {
        if (!openBreak(current)) silence.pause()
      },
      (error: unknown) => log(`case ${current.spec.id} silence refused ${errorName(error)}`),
    )
  }

  function playSilence(current: Run, why: string): void {
    const { silence } = current
    if (!silence || current.sounded === null) return
    log(`case ${current.spec.id} silence on: ${why}`)
    silence.play().catch((error: unknown) => {
      log(`case ${current.spec.id} silence refused ${errorName(error)}`)
    })
  }

  const openBreak = (current: Run) => {
    const last = current.breaks.at(-1)
    return last && !last.back ? last : undefined
  }

  function stopRetry(current: Run): void {
    if (current.retry !== null) clearTimeout(current.retry)
    current.retry = null
  }

  // A new address each time, so that it is the live program and not what is left of the old one.
  // Everything up to play() happens at once, inside the event that asked.
  function join(current: Run): void {
    stopRetry(current)
    current.moved = now()
    current.position = 0
    log(`case ${current.spec.id} joins ${wayName(current.file, current.answer)}, ${screen(isHidden())}`)
    current.audio.src = url(current.file, current.answer, current.spec)
    current.audio.play().then(
      () => log(`case ${current.spec.id} play() ok`),
      (error: unknown) => {
        const name = errorName(error)
        log(`case ${current.spec.id} play() refused ${name}`)
        // Other refusals come with an error event, or from something that took over.
        if (name === 'NotAllowedError' && !current.done) {
          note(current, `play() was refused (${name}), ${screen(isHidden())}`)
        }
      },
    )
  }

  function note(current: Run, text: string): void {
    if (current.notes.at(-1) !== text) current.notes.push(text)
  }

  function lost(current: Run, why: string, since = now()): void {
    let open = openBreak(current)
    if (!open) {
      open = { at: since, why, hidden: isHidden(), tries: 0 }
      current.breaks.push(open)
      playSilence(current, why)
      say('The sound broke off. Trying again...')
    }
    log(`case ${current.spec.id} lost: ${why}, try ${open.tries + 1}`)
    stopRetry(current)
    const wait = open.tries === 0 ? 0 : RETRY_MS[Math.min(open.tries, RETRY_MS.length) - 1]
    open.tries += 1
    // At once and inside the event: a locked device may never run a timer.
    if (wait === 0) join(current)
    else current.retry = setTimeout(() => join(current), wait)
  }

  function mediaEvent(current: Run, type: string): void {
    if (current.done) return
    const { audio } = current
    if (type === 'playing') {
      sounding(current)
      return
    }
    if (type === 'timeupdate') {
      check(current)
      return
    }
    if (current.wanted === 'paused') return
    if (type === 'waiting') playSilence(current, 'the player waits for data')
    if (type === 'ended') lost(current, 'the stream ended')
    else if (type === 'error') lost(current, `media error ${audio.error?.code ?? ''}`.trim())
    // A browser says pause just before ended.
    else if (type === 'pause' && !audio.ended && !openBreak(current)) {
      current.wanted = 'paused'
      note(current, `Paused by the device at ${minutes(now() - current.begun)}`)
      say('The device paused it. Play on the lock screen joins it again.')
    }
  }

  function sounding(current: Run): void {
    const at = now()
    // A try that still waits for its turn would break off what has just come back.
    stopRetry(current)
    current.silence?.pause()
    const open = openBreak(current)
    if (current.sounded === null) {
      current.sounded = at
      note(current, `First sound after ${((at - current.begun) / 1000).toFixed(1)} s`)
    }
    if (open) {
      open.back = { after: at - open.at, hidden: isHidden() }
      log(`case ${current.spec.id} ${describe(open)}`)
    }
    if (current.asked) {
      const took = ((at - current.asked.at) / 1000).toFixed(1)
      note(current, `${current.asked.action}: sound after ${took} s, ${screen(isHidden())}`)
      current.asked = null
    }
    current.moved = at
    say(`Playing ${kind(current.file)}.`)
  }

  function describe({ why, hidden, tries, back }: Break): string {
    const end = back
      ? `back after ${(back.after / 1000).toFixed(1)} s, ${screen(back.hidden)}`
      : 'never came back'
    return `Break, ${screen(hidden)} (${why}): ${end}, tries ${tries}`
  }

  function tick(current: Run): void {
    const at = now()
    const slept = at - current.ticked
    if (isHidden()) current.slowestTick = Math.max(current.slowestTick, slept)
    if (slept >= ASLEEP_MS) {
      log(`case ${current.spec.id} no timer ran for ${(slept / 1000).toFixed(1)} s, ${screen(isHidden())}`)
    }
    current.ticked = at
    check(current)
  }

  // From the timer and from the player's own events: a locked device may stop either.
  function check(current: Run): void {
    if (current.done) return
    const at = now()
    const { audio, spec } = current
    if (audio.currentTime !== current.position) {
      current.position = audio.currentTime
      current.moved = at
    }
    if (spec.minutes && current.sounded !== null && at - current.sounded >= spec.minutes * 60_000) {
      finish(current)
      return
    }
    if (current.wanted !== 'on') return
    if (current.retry === null && at - current.moved >= SILENT_MS) {
      lost(current, `no sound for ${SILENT_MS / 1000} s`, current.moved)
    }
    if (current.sounded !== null && at - current.named >= NAME_MS) {
      current.named = at
      void showName(current)
    }
  }

  async function showName(current: Run): Promise<void> {
    const hidden = isHidden()
    try {
      const response = await deps.fetch('/api/lab/live/now', { cache: 'no-store' })
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      const { name } = (await response.json()) as { name: string }
      if (current.done) return
      setName(current, name)
      if (hidden) current.names.changed += 1
      log(`case ${current.spec.id} name ${name}, ${screen(hidden)}`)
    } catch (error) {
      if (hidden) current.names.failed += 1
      log(`case ${current.spec.id} name failed ${errorName(error)}`)
    }
  }

  function setName(current: Run, title: string): void {
    if (!deps.mediaSession || typeof MediaMetadata === 'undefined') return
    const artist = `fig radio lab, ${kind(current.file)}`
    deps.mediaSession.metadata = new MediaMetadata({ title, artist })
  }

  function connectMediaSession(current: Run): void {
    const session = deps.mediaSession
    if (!session) {
      note(current, 'This browser has no media session')
      return
    }
    setName(current, 'Live')
    const handle = (action: MediaSessionAction) => {
      log(`case ${current.spec.id} media session ${action}, ${screen(isHidden())}`)
      if (action === 'pause') {
        note(current, `pause received, ${screen(isHidden())}`)
        current.wanted = 'paused'
        stopRetry(current)
        // The source stays, or the device may take the player off its lock screen.
        current.audio.pause()
        current.silence?.pause()
        say('Paused.')
        return
      }
      current.wanted = 'on'
      current.asked = { action, at: now() }
      if (action !== 'play') {
        current.file = FILES[1 - FILES.indexOf(current.file)] as File
        setName(current, 'Live')
      }
      join(current)
    }
    for (const action of ACTIONS) {
      try {
        session.setActionHandler(action, () => handle(action))
      } catch {
        log(`media session has no ${action}`)
      }
    }
  }

  function disconnectMediaSession(): void {
    const session = deps.mediaSession
    if (!session) return
    session.metadata = null
    for (const action of ACTIONS) {
      try {
        session.setActionHandler(action, null)
      } catch {
        // This browser does not know the action.
      }
    }
  }

  function finish(current: Run): void {
    if (current.done) return
    const at = now()
    current.done = true
    current.abort.abort()
    stopRetry(current)
    if (current.ticker !== null) clearInterval(current.ticker)
    if (current.hiddenSince !== null) current.hiddenMs += at - current.hiddenSince
    silence(current.audio)
    current.silence?.pause()
    disconnectMediaSession()
    if (current.asked) note(current, `${current.asked.action}: no sound came`)
    const silent = current.breaks.reduce((sum, one) => sum + (one.back?.after ?? at - one.at), 0)
    const whole = current.sounded === null ? 0 : at - current.sounded
    const lines = [
      current.sounded === null
        ? 'There never was any sound'
        : `Ran for ${minutes(whole)}, of which ${minutes(silent)} broken off`,
      wayName('live.mp3', current.answer),
      `Screen locked for ${minutes(current.hiddenMs)}`,
      ...current.notes,
      ...current.breaks.map(describe),
    ]
    if (current.hiddenMs > 0) {
      const slowest = (current.slowestTick / 1000).toFixed(1)
      const { changed, failed } = current.names
      lines.push(
        `While locked: the slowest timer took ${slowest} s, names fetched ${changed}, failed ${failed}`,
      )
    } else {
      lines.push('The screen was never locked, so this run does not test the lock screen.')
    }
    report(current.spec, lines)
  }

  function report(spec: Case, lines: string[]): void {
    log(`case ${spec.id} result: ${lines.join(' | ')}`, { result: { id: spec.id, lines } })
    void readRequests()
    showResult(spec, lines)
  }

  function fullReport(): string {
    const results = CASES.flatMap((spec) => {
      const lines = lastResult(spec.id)
      return lines ? [spec.title, ...lines.map((line) => `  ${line}`)] : []
    })
    return [
      'fig radio lab', ...about(VERSION), '', ...results,
      '', 'Requests the server saw', ...requests, '', 'Log', ...book.lines(),
    ].join('\n')
  }

  function clearAll(): void {
    book.clear()
    showList()
  }

  function say(message: string): void {
    if (status) status.textContent = message
  }

  function show(...children: Child[]): void {
    status = undefined
    root.replaceChildren(el('h1', { textContent: 'fig radio lab' }), ...children)
  }

  const notice = (text: string) => el('p', { className: 'notice', textContent: text })

  function showList(): void {
    const cutShort = book.interrupted()
    show(
      notice('Choose a case. Do them in order, one at a time. Case 1 picks the stream for the rest.'),
      ...(cutShort === undefined
        ? []
        : [notice(`Case ${cutShort} was still running when the page closed. The log is kept.`)]),
      ...CASES.flatMap((spec) => {
        const lines = lastResult(spec.id)
        const button = tap(spec.title, () => showCase(spec))
        return lines
          ? [button, el('p', { className: 'small', textContent: `Last run: ${lines[0]}` })]
          : [button]
      }),
      copyControls(fullReport, clearAll),
      ...about(VERSION).map((line) => el('p', { className: 'small', textContent: line })),
    )
  }

  const steps = (spec: Case) =>
    el('ol', {}, ...spec.steps.map((step) => el('li', { textContent: step })))

  function showCase(spec: Case): void {
    show(
      el('h2', { textContent: spec.title }),
      steps(spec),
      tap('Start', () => (spec.id === '1' ? startWays(spec) : start(spec)), { className: 'start' }),
      tap('Back to the cases', showList),
    )
  }

  function showRunning(spec: Case, slot: HTMLElement | undefined, stop: () => void): void {
    const message = el('p', { className: 'notice headline' })
    message.setAttribute('role', 'status')
    show(
      el('h2', { textContent: spec.title }),
      message,
      ...(slot ? [slot] : []),
      steps(spec),
      tap('End this case', stop),
    )
    status = message
    say('Starting...')
  }

  function showResult(spec: Case, lines: string[]): void {
    const [headline = '', ...rest] = lines
    const heard = el('p', { className: 'notice' })
    show(
      el('h2', { textContent: spec.title }),
      el(
        'div',
        { className: 'result' },
        el('p', { className: 'headline', textContent: headline }),
        ...rest.map((line) => el('p', { textContent: line })),
      ),
      el('p', { textContent: 'What did you hear? Tap one.' }),
      ...spec.heard.map((answer) =>
        tap(answer, () => {
          const all = [...lines, `Heard: ${answer}`]
          log(`case ${spec.id} heard: ${answer}`, { result: { id: spec.id, lines: all } })
          heard.textContent = `Noted: ${answer}.`
        }),
      ),
      heard,
      tap('Back to the cases', showList),
      copyControls(fullReport, clearAll),
    )
  }

  const pageEvent = (target: EventTarget, type: string, text: () => string, then?: () => void) => {
    target.addEventListener(
      type,
      () => {
        log(text())
        then?.()
      },
      { signal },
    )
  }
  // A sign that things may work again: do not wait for the next try.
  const tryNow = () => {
    if (run && !run.done && run.wanted === 'on' && run.retry !== null) join(run)
  }
  pageEvent(document, 'visibilitychange', () => `visibility ${document.visibilityState}`, () => {
    if (!run || run.done) return
    if (isHidden()) {
      run.hiddenSince = now()
      run.ticked = now()
      return
    }
    if (run.hiddenSince !== null) run.hiddenMs += now() - run.hiddenSince
    run.hiddenSince = null
    tryNow()
  })
  pageEvent(window, 'pagehide', () => 'pagehide')
  pageEvent(window, 'pageshow', () => 'pageshow')
  pageEvent(window, 'online', () => 'online', tryNow)
  pageEvent(window, 'offline', () => 'offline')

  log(`page loaded. ${about(VERSION).join('. ')}`)
  showList()
  void readRequests()
}

const mount = document.getElementById('lab')
if (mount) {
  startRadioLab(mount, {
    createAudio: () => document.createElement('audio'),
    createSilence: () =>
      el('audio', { src: URL.createObjectURL(quietClip()), loop: true, preload: 'auto' }),
    fetch: (url, init) => fetch(url, init),
    perfNow: () => performance.now(),
    dateNow: () => Date.now(),
    mediaSession: 'mediaSession' in navigator ? navigator.mediaSession : undefined,
  })
}
