// The playback lab (spec 7.4): what happens to audio with the screen locked.
// Plain DOM and no framework, so nothing sits between an event and play().

const VERSION = 1
const LOG_KEY = 'fig-lab-log'
const LOG_LIMIT = 3000
// timeupdate and progress fire several times a second, which would bury the rest.
const THROTTLE_MS = 5000
// A change this much later than the tone's length is reported as late.
const LATE_MS = 1500

const MEDIA_EVENTS = [
  'loadstart', 'progress', 'suspend', 'abort', 'error', 'emptied', 'stalled', 'loadedmetadata',
  'loadeddata', 'canplay', 'canplaythrough', 'playing', 'waiting', 'seeking', 'seeked', 'ended',
  'durationchange', 'timeupdate', 'play', 'pause', 'ratechange', 'volumechange',
]
// No seekbackward or seekforward: with them, iOS shows those instead of previous and next.
const ACTIONS: MediaSessionAction[] = ['play', 'pause', 'previoustrack', 'nexttrack', 'seekto']

interface Tone {
  name: string
  label: string
  seconds: number
}
const THREE: Tone[] = [
  { name: 'low', label: 'low', seconds: 20 },
  { name: 'middle', label: 'middle', seconds: 20 },
  { name: 'high', label: 'high', seconds: 20 },
]
const SPLIT: Tone[] = [
  { name: 'split-1', label: 'first half', seconds: 10 },
  { name: 'split-2', label: 'second half', seconds: 10 },
]

interface Case {
  id: string
  title: string
  tones: Tone[]
  // network: change the source to a URL. memory: download the next one while this one plays.
  // held: download everything before Start.
  from: 'network' | 'memory' | 'held'
  elements: 1 | 2
  mediaSession?: boolean
  offline?: boolean
  steps: string[]
}

const HEAR = 'You will hear a low tone, then a middle tone, then a high tone, 20 seconds each.'
const PLAIN_STEPS = [
  'Turn the volume up.',
  'Tap Start.',
  'Lock the screen right away, while the low tone plays.',
  'Wait until you have heard three tones, about one minute.',
  'Unlock.',
]
const SPLIT_STEPS = [
  'You will hear one steady tone for 20 seconds. It is in two files that join halfway.',
  'Tap Start, then lock the screen right away.',
  'Listen for a click or a silence about 10 seconds in. Unlock when the tone ends.',
]

const CASES: Case[] = [
  {
    id: '1', title: 'Case 1: one player, next tone from the network', tones: THREE,
    from: 'network', elements: 1, steps: [HEAR, ...PLAIN_STEPS],
  },
  {
    id: '2', title: 'Case 2: one player, next tone downloaded first', tones: THREE,
    from: 'memory', elements: 1, steps: [HEAR, ...PLAIN_STEPS],
  },
  {
    id: '3', title: 'Case 3: downloaded tones with the network off', tones: THREE,
    from: 'held', elements: 1, offline: true,
    steps: [
      HEAR,
      'Tap Download and wait until this page says the tones are downloaded.',
      'Turn on airplane mode. In Control Center, check that Wi-Fi is off too.',
      'Tap Start and lock the screen right away.',
      'Wait until you have heard three tones, about one minute. Unlock.',
      'Turn airplane mode off.',
    ],
  },
  {
    id: '4', title: 'Case 4: two players taking turns', tones: THREE,
    from: 'memory', elements: 2, steps: [HEAR, ...PLAIN_STEPS],
  },
  {
    id: '5', title: 'Case 5: lock screen buttons', tones: THREE,
    from: 'memory', elements: 1, mediaSession: true,
    steps: [
      HEAR,
      'Tap Start and lock the screen.',
      'On the lock screen, tap pause, wait a moment, and tap play.',
      'Drag the time bar, then tap next, then tap previous.',
      'Note which buttons are missing or do nothing.',
      'Let the tones play to the end, then unlock.',
    ],
  },
  {
    id: '1-offline', title: 'Extra: case 1 with the network off (to compare)', tones: THREE,
    from: 'network', elements: 1, offline: true,
    steps: [
      'Silence after the first tone is expected here.',
      'Tap Start and wait until this page says to turn on airplane mode.',
      'Turn it on, check that Wi-Fi is off too, and lock the screen.',
      'Wait one minute. Unlock. Turn airplane mode off.',
      'If the case has not ended, tap Stop this case.',
    ],
  },
  {
    id: 'gap-1', title: 'Extra: listen for a gap, one player', tones: SPLIT,
    from: 'memory', elements: 1, steps: SPLIT_STEPS,
  },
  {
    id: 'gap-2', title: 'Extra: listen for a gap, two players', tones: SPLIT,
    from: 'memory', elements: 2, steps: SPLIT_STEPS,
  },
]

export interface LabDeps {
  createAudio: () => HTMLAudioElement
  fetch: (url: string, init?: RequestInit) => Promise<Response>
  createUrl: (blob: Blob) => string
  revokeUrl: (url: string) => void
  perfNow: () => number
  dateNow: () => number
  mediaSession?: {
    metadata: MediaMetadata | null
    setActionHandler: (
      action: MediaSessionAction,
      handler: MediaSessionActionHandler | null,
    ) => void
    setPositionState?: (state?: MediaPositionState) => void
  }
}

interface Entry {
  date: number
  perf: number
  text: string
  // Set on the lines the page reads back.
  started?: string
  result?: { id: string; lines: string[] }
}

interface Change {
  from: number
  endedPerf: number
  endedDate: number
  hidden: boolean
  source: string
  gap?: number
  late?: number
}

interface Run {
  spec: Case
  players: HTMLAudioElement[]
  active: number
  index: number
  changes: Change[]
  actions: string[]
  // When the current tone began to sound, by the clock. Unknown after a pause or a seek.
  startedDate: number | null
  abort: AbortController
  reachable: boolean
  done: boolean
}

type Child = Node | string

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<HTMLElementTagNameMap[K]> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = Object.assign(document.createElement(tag), props)
  node.append(...children)
  return node
}

function tap(label: string, onClick: () => void, props: Partial<HTMLButtonElement> = {}) {
  const node = el('button', { type: 'button', textContent: label, ...props })
  node.addEventListener('click', onClick)
  return node
}

let stopListening: AbortController | undefined

export function startLab(root: HTMLElement, deps: LabDeps): void {
  stopListening?.abort()
  stopListening = new AbortController()
  const { signal } = stopListening

  const entries = load()
  const throttled = new Map<string, number>()
  const blobs = new Map<string, string>()
  const pending = new Set<string>()
  let generation = 0
  let run: Run | undefined
  let ready: boolean | undefined
  let status: HTMLElement | undefined

  function load(): Entry[] {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(LOG_KEY) ?? '[]')
      return Array.isArray(saved) ? (saved as Entry[]) : []
    } catch {
      return []
    }
  }

  function log(text: string, extra: Partial<Entry> = {}): void {
    entries.push({ date: deps.dateNow(), perf: Math.round(deps.perfNow()), text, ...extra })
    if (entries.length > LOG_LIMIT) entries.splice(0, entries.length - LOG_LIMIT)
    try {
      // Written each time: a page killed in the background gets no chance later.
      localStorage.setItem(LOG_KEY, JSON.stringify(entries))
    } catch {
      // Storage is full or refused. The log in memory is still complete.
    }
  }

  const standalone = () =>
    (navigator as { standalone?: boolean }).standalone === true ||
    window.matchMedia?.('(display-mode: standalone)').matches === true

  const about = () => [
    `Version ${VERSION}`,
    `Browser: ${navigator.userAgent}`,
    `Home screen app: ${standalone() ? 'yes' : 'no'}`,
  ]

  function lastResult(id: string): string[] | undefined {
    for (let at = entries.length - 1; at >= 0; at--) {
      const result = entries[at]?.result
      if (result?.id === id) return result.lines
    }
    return undefined
  }

  // The case that began last and never reported a result.
  function interrupted(): string | undefined {
    for (let at = entries.length - 1; at >= 0; at--) {
      const entry = entries[at]
      if (entry?.result) return undefined
      if (entry?.started !== undefined) return entry.started
    }
    return undefined
  }

  const toneUrl = (tone: Tone) => `/api/lab/tones/${tone.name}.wav?n=${deps.dateNow()}`

  async function download(tone: Tone): Promise<boolean> {
    if (blobs.has(tone.name)) return true
    if (pending.has(tone.name)) return false
    const mine = generation
    pending.add(tone.name)
    log(`download ${tone.name} start`)
    try {
      const response = await deps.fetch(toneUrl(tone), { cache: 'no-store' })
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      const blob = await response.blob()
      if (mine !== generation) return false
      blobs.set(tone.name, deps.createUrl(blob))
      log(`download ${tone.name} done, ${blob.size} bytes`)
      return true
    } catch (error) {
      log(`download ${tone.name} failed: ${String(error)}`)
      return false
    } finally {
      if (mine === generation) pending.delete(tone.name)
    }
  }

  function release(): void {
    generation += 1
    for (const url of blobs.values()) deps.revokeUrl(url)
    blobs.clear()
    pending.clear()
  }

  // Put tone `index` into a player: the copy in memory if there is one.
  function assign(current: Run, player: HTMLAudioElement, index: number): string {
    const tone = current.spec.tones[index] as Tone
    const held = current.spec.from === 'network' ? undefined : blobs.get(tone.name)
    player.src = held ?? toneUrl(tone)
    const source = held ? 'memory' : 'network'
    log(`case ${current.spec.id} source ${name(current, player)}: ${tone.name} from ${source}`)
    return source
  }

  const name = (current: Run, player: HTMLAudioElement) =>
    current.players.indexOf(player) === 0 ? 'A' : 'B'

  const player = (current: Run) => current.players[current.active] as HTMLAudioElement

  // Get the tone after the current one ready, without holding anything up.
  function prepare(current: Run): void {
    const index = current.index + 1
    const tone = current.spec.tones[index]
    if (!tone) return
    const idle = current.spec.elements === 2 ? current.players[1 - current.active] : undefined
    const loadIdle = () => {
      if (!idle) return
      assign(current, idle, index)
      idle.load()
    }
    // Called in the tap for the first change, which lets iOS play this element later.
    loadIdle()
    if (current.spec.from !== 'memory') return
    void download(tone).then((ok) => {
      if (ok && !current.done && current.index === index - 1) loadIdle()
    })
  }

  function play(current: Run): void {
    const target = player(current)
    const label = name(current, target)
    const index = current.index
    log(`case ${current.spec.id} play() ${label} pos=${target.currentTime.toFixed(2)}`)
    const refused = (error: unknown) => {
      const kind = error instanceof Error || error instanceof DOMException ? error.name : 'Error'
      log(`case ${current.spec.id} play() refused ${kind} ${label}`)
      // AbortError only says that something else took over, such as a pause.
      if (kind !== 'AbortError' && current.index === index) {
        finish(current, `Failed: play() was refused (${kind}) at tone ${index + 1}`)
      }
    }
    try {
      target.play().then(() => log(`case ${current.spec.id} play() ok ${label}`), refused)
    } catch (error) {
      refused(error)
    }
  }

  function start(spec: Case): void {
    const current: Run = {
      spec,
      players: [],
      active: 0,
      index: 0,
      changes: [],
      actions: [],
      startedDate: null,
      abort: new AbortController(),
      reachable: false,
      done: false,
    }
    run = current
    throttled.clear()
    log(`case ${spec.id} start, version ${VERSION}`, { started: spec.id })
    for (let i = 0; i < spec.elements; i++) {
      const audio = deps.createAudio()
      audio.preload = 'auto'
      for (const type of MEDIA_EVENTS) {
        audio.addEventListener(type, () => mediaEvent(current, audio, type), {
          signal: current.abort.signal,
        })
      }
      current.players.push(audio)
    }
    showRunning(current)
    assign(current, player(current), 0)
    play(current)
    prepare(current)
    if (spec.mediaSession) connectMediaSession(current)
    if (spec.offline && spec.from === 'held') {
      // Only tells whether the run tested anything. Nothing waits for it.
      deps.fetch('/api/health', { cache: 'no-store' }).then(
        () => {
          current.reachable = true
          log(`case ${spec.id} network still reachable`)
        },
        () => log(`case ${spec.id} network not reachable`),
      )
    }
  }

  function mediaEvent(current: Run, audio: HTMLAudioElement, type: string): void {
    const label = name(current, audio)
    if (type === 'timeupdate' || type === 'progress') {
      const key = `${label} ${type}`
      const last = throttled.get(key)
      if (last !== undefined && deps.perfNow() - last < THROTTLE_MS) return
      throttled.set(key, deps.perfNow())
    }
    const failure = type === 'error' && audio.error ? ` code=${audio.error.code}` : ''
    log(`case ${current.spec.id} ${label} ${type} pos=${audio.currentTime.toFixed(2)}${failure}`)
    if (current.done || audio !== player(current)) return
    if (type === 'ended') ended(current)
    else if (type === 'playing') playing(current)
    else if ((type === 'pause' && !audio.ended) || type === 'seeking') current.startedDate = null
    else if (type === 'error') {
      finish(current, `Failed: media error${failure} at tone ${current.index + 1}`)
    } else if (type === 'timeupdate' && current.spec.offline && current.spec.from === 'network') {
      const loaded = audio.buffered.length ? audio.buffered.end(audio.buffered.length - 1) : 0
      if (current.index === 0 && (loaded >= 19.5 || audio.currentTime >= 8)) {
        say('Now turn on airplane mode, check that Wi-Fi is off, and lock the screen.')
      }
    }
    if (type === 'playing' || type === 'seeked') positionState(current)
  }

  function ended(current: Run): void {
    if (current.index === current.spec.tones.length - 1) {
      finish(current, `All ${current.spec.tones.length} tones played`)
      return
    }
    const change: Change = {
      from: current.index,
      endedPerf: deps.perfNow(),
      endedDate: deps.dateNow(),
      hidden: document.visibilityState === 'hidden',
      source: 'network',
    }
    const tone = current.spec.tones[current.index] as Tone
    if (current.startedDate !== null) {
      const late = change.endedDate - current.startedDate - tone.seconds * 1000
      if (late > LATE_MS) change.late = late
    }
    current.changes.push(change)
    advance(current, current.index + 1, change)
  }

  // Everything up to play() happens at once, inside the event that asked: iOS may
  // refuse a play() that comes later.
  function advance(current: Run, index: number, change?: Change): void {
    current.startedDate = null
    current.index = index
    let source: string
    if (current.spec.elements === 2) {
      current.active = 1 - current.active
      const target = player(current)
      source = target.src.startsWith('blob:') ? 'memory' : 'network'
    } else {
      source = assign(current, player(current), index)
    }
    if (change) change.source = source
    play(current)
    prepare(current)
    say(playingText(current))
    positionState(current)
  }

  function playing(current: Run): void {
    const change = current.changes.at(-1)
    if (change && change.gap === undefined && change.from === current.index - 1) {
      change.gap = Math.round(deps.perfNow() - change.endedPerf)
      const byClock = deps.dateNow() - change.endedDate
      if (byClock - change.gap > LATE_MS) change.late = (change.late ?? 0) + byClock
      log(`case ${current.spec.id} ${describe(change)}`)
    }
    current.startedDate = deps.dateNow() - player(current).currentTime * 1000
  }

  function describe(change: Change): string {
    const gap = change.gap === undefined ? 'the next tone never started' : `gap ${change.gap} ms`
    const late = change.late === undefined ? '' : `, ${(change.late / 1000).toFixed(1)} s late`
    const screen = change.hidden ? 'screen locked' : 'screen on'
    const from = `Change ${change.from + 1} to ${change.from + 2}`
    return `${from}: ${gap}, ${screen}, from ${change.source}${late}`
  }

  function positionState(current: Run): void {
    if (!current.spec.mediaSession) return
    const audio = player(current)
    const tone = current.spec.tones[current.index] as Tone
    try {
      deps.mediaSession?.setPositionState?.({
        duration: tone.seconds,
        position: Math.min(audio.currentTime || 0, tone.seconds),
        playbackRate: 1,
      })
    } catch (error) {
      log(`media session position refused: ${String(error)}`)
    }
  }

  function connectMediaSession(current: Run): void {
    const session = deps.mediaSession
    if (!session) {
      log(`case ${current.spec.id} this browser has no media session`)
      return
    }
    if (typeof MediaMetadata !== 'undefined') {
      session.metadata = new MediaMetadata({ title: 'Test tones', artist: 'fig playback lab' })
    }
    const handle = (action: MediaSessionAction, details: MediaSessionActionDetails) => {
      const audio = player(current)
      current.actions.push(action)
      log(`case ${current.spec.id} media session ${action} pos=${audio.currentTime.toFixed(2)}`)
      if (action === 'play') play(current)
      else if (action === 'pause') audio.pause()
      else if (action === 'nexttrack') {
        if (current.index < current.spec.tones.length - 1) advance(current, current.index + 1)
      } else if (action === 'previoustrack') advance(current, Math.max(0, current.index - 1))
      else {
        current.startedDate = null
        audio.currentTime = details.seekTime ?? 0
        positionState(current)
      }
    }
    for (const action of ACTIONS) {
      try {
        session.setActionHandler(action, (details) => handle(action, details))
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

  function end(current: Run): void {
    current.done = true
    current.abort.abort()
    for (const audio of current.players) {
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
    }
    if (current.spec.mediaSession) disconnectMediaSession()
    release()
  }

  function finish(current: Run, headline: string): void {
    if (current.done) return
    end(current)
    const lines = [headline, ...current.changes.map(describe)]
    if (current.changes.some((change) => !change.hidden)) {
      lines.push('The screen was on at a change, so this run does not test the lock screen there.')
    }
    if (current.reachable) {
      lines.push('The network still answered, so this run does not test playing offline.')
    }
    if (current.spec.mediaSession) {
      lines.push(`Buttons received: ${current.actions.join(', ') || 'none'}`)
    }
    log(`case ${current.spec.id} result: ${lines.join(' | ')}`, {
      result: { id: current.spec.id, lines },
    })
    showResult(current.spec, lines)
  }

  function playingText(current: Run): string {
    const tone = current.spec.tones[current.index] as Tone
    return `Tone ${current.index + 1} of ${current.spec.tones.length} (${tone.label}).`
  }

  function say(message: string): void {
    if (status) status.textContent = message
  }

  function report(): string {
    const results = CASES.flatMap((spec) => {
      const lines = lastResult(spec.id)
      return lines ? [spec.title, ...lines.map((line) => `  ${line}`)] : []
    })
    const lines = entries.map(
      (entry) => `${new Date(entry.date).toISOString()} perf=${entry.perf} ${entry.text}`,
    )
    return ['fig playback lab', ...about(), '', ...results, '', 'Log', ...lines].join('\n')
  }

  // Plain HTTP has no clipboard API, so the text is also shown, selected, to copy by hand.
  function copyControls(): HTMLElement {
    const out = el('div')
    let armed = false
    const clear = tap('Clear results', () => {
      if (!armed) {
        armed = true
        clear.textContent = 'Tap again to clear'
        return
      }
      entries.length = 0
      log('results cleared')
      showList()
    })
    const copy = () => {
      const box = el('textarea', { value: report(), readOnly: true })
      const note = el('p', { className: 'notice' })
      out.replaceChildren(note, box)
      box.focus()
      box.setSelectionRange(0, box.value.length)
      const byHand = 'To copy, touch and hold to copy the selected text in the box.'
      let copied = false
      try {
        copied = document.execCommand('copy')
      } catch {
        // Not there. The box is.
      }
      note.textContent = copied ? `Copied. If pasting gives nothing: ${byHand}` : byHand
    }
    return el('div', {}, tap('Copy results', copy), out, clear)
  }

  function show(...children: Child[]): void {
    status = undefined
    root.replaceChildren(el('h1', { textContent: 'fig playback lab' }), ...children)
  }

  function showList(): void {
    const cut = interrupted()
    const items = CASES.flatMap((spec) => {
      const lines = lastResult(spec.id)
      const button = tap(spec.title, () => showCase(spec), { disabled: ready !== true })
      return lines
        ? [button, el('p', { className: 'small', textContent: `Last run: ${lines[0]}` })]
        : [button]
    })
    const notice =
      ready === false
        ? 'The tones could not be loaded. Check the server, then reload this page.'
        : ready === undefined
          ? 'Loading the tones...'
          : 'Choose a case. Do them in order, one at a time.'
    show(
      el('p', { className: 'notice', textContent: notice }),
      ...(cut === undefined
        ? []
        : [
            el('p', {
              className: 'notice',
              textContent: `Case ${cut} was still running when the page closed or was reloaded. The log is kept.`,
            }),
          ]),
      ...items,
      copyControls(),
      ...about().map((line) => el('p', { className: 'small', textContent: line })),
    )
  }

  function showCase(spec: Case): void {
    release()
    const startButton = tap('Start', () => start(spec), {
      className: 'start',
      disabled: spec.from === 'held',
    })
    const controls: Child[] = [startButton]
    if (spec.from === 'held') {
      const note = el('p', { className: 'notice' })
      const fetchAll = tap('Download', () => {
        note.textContent = 'Downloading...'
        void Promise.all(spec.tones.map(download)).then((done) => {
          const all = done.every(Boolean)
          startButton.disabled = !all
          note.textContent = all
            ? 'Downloaded. Now turn on airplane mode, check that Wi-Fi is off, and tap Start.'
            : 'The download failed. Check the network and tap Download again.'
        })
      })
      controls.unshift(fetchAll, note)
    }
    show(
      el('h2', { textContent: spec.title }),
      el('ol', {}, ...spec.steps.map((step) => el('li', { textContent: step }))),
      ...controls,
      tap('Back to the cases', showList),
    )
  }

  function showRunning(current: Run): void {
    const message = el('p', { className: 'notice headline' })
    message.setAttribute('role', 'status')
    show(
      el('h2', { textContent: current.spec.title }),
      message,
      el('ol', {}, ...current.spec.steps.map((step) => el('li', { textContent: step }))),
      tap('Stop this case', () => {
        finish(current, `Stopped during tone ${current.index + 1} of ${current.spec.tones.length}`)
      }),
    )
    status = message
    say(playingText(current))
  }

  function showResult(spec: Case, lines: string[]): void {
    const [headline = '', ...rest] = lines
    const heard = el('p', { className: 'notice' })
    const answers = ['All tones, no gap', 'All tones, with a gap', 'Some tones were missing']
    show(
      el('h2', { textContent: spec.title }),
      el(
        'div',
        { className: 'result' },
        el('p', { className: 'headline', textContent: headline }),
        ...rest.map((line) => el('p', { textContent: line })),
      ),
      ...(spec.offline ? [el('p', { textContent: 'Now turn airplane mode off.' })] : []),
      el('p', { textContent: 'What did you hear? Tap one.' }),
      ...answers.map((answer) =>
        tap(answer, () => {
          const all = [...(lastResult(spec.id) ?? []), `Heard: ${answer}`]
          log(`case ${spec.id} heard: ${answer}`, { result: { id: spec.id, lines: all } })
          heard.textContent = `Noted: ${answer}.`
        }),
      ),
      heard,
      tap('Back to the cases', showList),
      copyControls(),
    )
  }

  const pageEvent = (target: EventTarget, type: string, text: () => string) => {
    target.addEventListener(
      type,
      () => {
        const position =
          run && !run.done ? ` pos=${player(run).currentTime.toFixed(2)} tone=${run.index + 1}` : ''
        log(`${text()}${position}`)
      },
      { signal },
    )
  }
  pageEvent(document, 'visibilitychange', () => `visibility ${document.visibilityState}`)
  pageEvent(window, 'pagehide', () => 'pagehide')
  pageEvent(window, 'pageshow', () => 'pageshow')
  pageEvent(window, 'online', () => 'online')
  pageEvent(window, 'offline', () => 'offline')
  document.addEventListener(
    'visibilitychange',
    () => {
      if (document.visibilityState !== 'visible' || !run || run.done) return
      if (player(run).paused) {
        say(
          `${playingText(run)} If you hear nothing and have waited a minute, tap Stop this case.`,
        )
      }
    },
    { signal },
  )

  log(`page loaded. ${about().join('. ')}`)
  showList()
  void deps
    .fetch(`/api/lab/tones/low.wav?n=${deps.dateNow()}`, { cache: 'no-store' })
    .then((response) => response.ok)
    .catch(() => false)
    .then((ok) => {
      ready = ok
      log(ok ? 'tones ready' : 'tones failed to load')
      // Only if the list is still what is shown.
      if (!run) showList()
    })
}

const mount = document.getElementById('lab')
if (mount) {
  startLab(mount, {
    createAudio: () => document.createElement('audio'),
    fetch: (url, init) => fetch(url, init),
    createUrl: (blob) => URL.createObjectURL(blob),
    revokeUrl: (url) => URL.revokeObjectURL(url),
    perfNow: () => performance.now(),
    dateNow: () => Date.now(),
    mediaSession: 'mediaSession' in navigator ? navigator.mediaSession : undefined,
  })
}
