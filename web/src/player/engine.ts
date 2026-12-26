import { signal, type ReadonlySignal } from '@preact/signals'
import { createGapless, EARLY_S, lengthIsExact, TIMED_FROM_S } from './gapless'
import { createPreloader } from './preload'

/** Something to play, as the server prepared it. */
export interface Source {
  trackId: number
  rowKey: string
  url: string
  mime: string
  bytes: number
}

/**
 * - `loading`: it should play, and has not started yet
 * - `stalled`: it should play and has played, and the position stands still
 * - `failed`: it gave up, some time after the last sound. play() tries again at the same position
 */
export type Status = 'idle' | 'loading' | 'playing' | 'paused' | 'stalled' | 'failed'

export interface EngineState {
  rowKey: string | null
  status: Status
  positionMs: number
  /** 0 while the length is not known. */
  durationMs: number
}

export interface Engine {
  state: ReadonlySignal<EngineState>
  /**
   * Replaces what is playing. This also drops the track given to setNext, unless `source` is
   * for the row that is already loaded.
   */
  load(source: Source, options: { autoplay: boolean; startMs?: number }): void
  /** Downloads it, and plays it when the current one ends. */
  setNext(source: Source | null): void
  play(): void
  pause(): void
  seek(ms: number): void
  /** Someone is looking, or the network may be back: do not wait for the next try. */
  retryNow(): void
  /** The track is over now: the last chance to say with setNext what follows. */
  onEnding(callback: () => void): void
  /** Moved to the next one by itself. */
  onAdvance(callback: (rowKey: string) => void): void
  /** Ended with no next one. The engine is then idle. */
  onEnd(callback: () => void): void
  /** The browser cannot decode this file. The status is `failed` until the next load. */
  onUndecodable(callback: (source: Source) => void): void
}

export interface EngineOptions {
  audio?: HTMLAudioElement
  /** A second element. With it, a track in memory starts right where the one before it ends. */
  spare?: HTMLAudioElement
  fetch?: typeof fetch
  timers?: {
    setTimeout: (callback: () => void, ms: number) => number
    clearTimeout: (id: number) => void
  }
  createObjectURL?: (blob: Blob) => string
  revokeObjectURL?: (url: string) => void
  /** Where `online` events are fired. */
  network?: EventTarget
}

/** The last delay is used from then on. */
const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 15_000]
/**
 * This long after the last sound, nobody expects the music to come back by itself. It goes by the
 * clock, so that a page that slept in a pocket for an hour does not start to play.
 */
export const KEEP_TRYING_MS = 10 * 60_000
const PROBE_TIMEOUT_MS = 10_000
const TICK_MS = 500
/** Ticks without movement until `stalled`. */
const STALL_TICKS = 3
/** Ticks without new data that count as a network failure once the position stands still. */
const LOST_TICKS = 20
/** Ticks with movement after which the retry delays start over. */
const RECOVERED_TICKS = 10
/** A seek stops this far before the end, so that only playing on ends a track. */
const END_GUARD_S = 0.25
/** The next download may start with this much of the current track in hand, */
const AHEAD_S = 30
/** or with this much if the browser has stopped fetching. Chrome holds only a few megabytes. */
const AHEAD_IDLE_S = 8

const HAVE_NOTHING = 0
const HAVE_FUTURE_DATA = 3
const NETWORK_IDLE = 1
const MEDIA_ERR_DECODE = 3
const MEDIA_ERR_SRC_NOT_SUPPORTED = 4

/** The player. Make one for the life of the page: iOS ties the permission to play to its element. */
export function createEngine(options: EngineOptions = {}): Engine {
  const first = options.audio ?? new Audio()
  /** The element that plays. */
  let audio = first
  const request: typeof fetch = options.fetch ?? ((input, init) => fetch(input, init))
  const timers = options.timers ?? {
    setTimeout: (callback: () => void, ms: number) => window.setTimeout(callback, ms),
    clearTimeout: (id: number) => window.clearTimeout(id),
  }
  const createObjectURL = options.createObjectURL ?? ((blob: Blob) => URL.createObjectURL(blob))
  const revokeObjectURL = options.revokeObjectURL ?? ((url: string) => URL.revokeObjectURL(url))

  const state = signal<EngineState>({ rowKey: null, status: 'idle', positionMs: 0, durationMs: 0 })
  let gapless = options.spare ? createGapless({ spare: options.spare, revokeObjectURL, timers }) : null
  const preloader = createPreloader({
    fetch: request,
    createObjectURL,
    revokeObjectURL,
    timers,
    onHeld: () => gapless?.prepare(preloader.blobUrl),
  })
  /** The current track once more, when it plays from the network: it goes on from here if that fails. */
  const copy = createPreloader({
    fetch: request,
    createObjectURL,
    revokeObjectURL,
    timers,
    onHeld: () => {
      const { status } = state.peek()
      if (running() && status !== 'failed' && (broken || status === 'stalled')) reopen()
    },
  })
  const endingCallbacks: (() => void)[] = []
  const advanceCallbacks: ((rowKey: string) => void)[] = []
  const endCallbacks: (() => void)[] = []
  const undecodableCallbacks: ((source: Source) => void)[] = []

  let current: { source: Source; blobUrl: string | null; exact: boolean } | null = null
  /** The caller wants sound. */
  let wanted = false
  /** The browser paused by itself. */
  let interrupted = false
  /** The element holds a source that failed, so it has to be opened again. */
  let broken = false
  /** Where to start, in seconds, until the element has taken it over. */
  let startAt: number | null = null
  /** Blob URLs to release once the element has moved on. */
  let discarded: string[] = []
  let playAttempt = 0
  /** Starts the next track at the end of this one. */
  let switchTimer: number | null = null

  let retries = 0
  /** When the sound stopped, or should have started, for want of data. */
  let lostAt: number | null = null
  let retryTimer: number | null = null
  let probe: AbortController | null = null

  let tickTimer: number | null = null
  let lastTime = 0
  let moved = false
  let stillTicks = 0
  let silentTicks = 0
  let movingTicks = 0

  const running = () => wanted && !interrupted

  // peek() everywhere, so an effect that calls the engine does not come to depend on the state.
  function update(change: Partial<EngineState>): void {
    const old = state.peek()
    const next = { ...old, ...change }
    if ((Object.keys(next) as (keyof EngineState)[]).some((key) => next[key] !== old[key])) {
      state.value = next
    }
  }

  const knownDuration = () =>
    Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : null

  function clampToEnd(seconds: number): number {
    const duration = knownDuration()
    const end = duration === null ? Infinity : Math.max(0, duration - END_GUARD_S)
    return Math.min(Math.max(0, seconds), end)
  }

  // Opening a source

  /** Everything here is synchronous, so it can run inside an `ended` handler. */
  function open(seconds: number): void {
    if (!current) return
    cancelRecovery()
    cancelSwitch()
    broken = false
    startAt = seconds > 0 ? seconds : null
    resetMotion()
    lastTime = 0
    audio.preload = wanted ? 'auto' : 'metadata'
    audio.src = current.blobUrl ?? current.source.url
    if (running()) startPlayback()
  }

  function replace(source: Source, blobUrl: string | null, exact: boolean, startMs: number): void {
    gapless?.silence()
    discardBlob()
    current = { source, blobUrl, exact }
    copy.set(blobUrl ? null : source)
    interrupted = false
    retries = 0
    lostAt = null
    open(startMs / 1000)
    update({
      rowKey: source.rowKey,
      status: wanted ? 'loading' : 'paused',
      positionMs: startMs,
      durationMs: 0,
    })
  }

  /** Opens the current source again where it was, from its copy or else from the network. */
  function reopen(): void {
    discardBlob()
    if (current && copy.blobUrl) {
      current.exact = copy.exact || current.exact
      current.blobUrl = copy.take()
    }
    open(state.peek().positionMs / 1000)
  }

  function startPlayback(refused?: () => void): void {
    const attempt = ++playAttempt
    interrupted = false
    startTicking()
    // Old browsers return nothing.
    const result = audio.play() as Promise<void> | undefined
    result?.catch((error: unknown) => {
      if (attempt !== playAttempt) return
      const name = (error as { name?: unknown } | null)?.name
      // AbortError: a newer load or a pause cut it short. NotSupportedError: `error` handles it.
      if (name === 'AbortError' || name === 'NotSupportedError') return
      if (refused) {
        refused()
        return
      }
      wanted = false
      stopTicking()
      update({ status: 'paused' })
    })
  }

  function discardBlob(): void {
    if (!current?.blobUrl) return
    discarded.push(current.blobUrl)
    current.blobUrl = null
  }

  /** Revoking a blob URL while the element still uses it breaks playback. */
  function releaseDiscarded(): void {
    for (const url of discarded) revokeObjectURL(url)
    discarded = []
  }

  function applyStart(): void {
    if (startAt === null) return
    const target = clampToEnd(startAt)
    audio.currentTime = target
    lastTime = audio.currentTime
    if (Math.abs(lastTime - target) < 1) startAt = null
    update({ positionMs: Math.round(target * 1000) })
  }

  // The end of a track

  function finish(): void {
    cancelSwitch()
    for (const callback of endingCallbacks) callback()
    const next = preloader.source
    if (next) {
      wanted = true
      const { exact } = preloader
      const ready = gapless?.ready(preloader.blobUrl)
      const blobUrl = preloader.take()
      if (ready) change(next, blobUrl, exact)
      else {
        gapless?.prepare(null)
        replace(next, blobUrl, exact, 0)
      }
      for (const callback of advanceCallbacks) callback(next.rowKey)
      return
    }
    discardBlob()
    copy.set(null)
    current = null
    wanted = false
    stopTicking()
    update({ rowKey: null, status: 'idle', positionMs: 0, durationMs: 0 })
    for (const callback of endCallbacks) callback()
  }

  /** Goes on in the other element, which has the next track open already. */
  function change(source: Source, blobUrl: string | null, exact: boolean): void {
    const old = audio
    cancelRecovery()
    releaseDiscarded()
    audio = gapless!.swap(old, current?.blobUrl ?? null)
    current = { source, blobUrl, exact }
    copy.set(null)
    broken = false
    startAt = null
    retries = 0
    lostAt = null
    resetMotion()
    lastTime = 0
    startPlayback(() => {
      // This browser wants a tap for each element. The first one has had it.
      gapless?.silence()
      gapless = null
      audio.removeAttribute('src')
      audio.load()
      audio = old
      current = null
      replace(source, blobUrl, exact, 0)
    })
    if (old.ended) gapless!.silence()
    update({
      rowKey: source.rowKey,
      status: 'playing',
      positionMs: 0,
      durationMs: Math.round((knownDuration() ?? 0) * 1000),
    })
  }

  function cancelSwitch(): void {
    if (switchTimer !== null) timers.clearTimeout(switchTimer)
    switchTimer = null
  }

  /**
   * `ended` comes a little after the last sound, so the next track is started by the clock. If
   * anything is in doubt this does nothing, and `ended` starts it.
   */
  function timeSwitch(): void {
    if (switchTimer !== null || !current?.exact || !gapless?.ready(preloader.blobUrl)) return
    if (!running() || broken || startAt !== null || audio.paused || audio.seeking) return
    const left = (knownDuration() ?? Infinity) - audio.currentTime
    if (left <= 0 || left > TIMED_FROM_S) return
    switchTimer = timers.setTimeout(() => {
      switchTimer = null
      if (!running() || broken || audio.paused || audio.seeking) return
      if ((knownDuration() ?? Infinity) - audio.currentTime > EARLY_S) return
      // If nothing is to follow any more, the track plays its last moment, and `ended` comes.
      for (const callback of endingCallbacks) callback()
      if (gapless?.ready(preloader.blobUrl)) finish()
    }, left * 1000)
  }

  // Failures

  function cancelRecovery(): void {
    if (retryTimer !== null) timers.clearTimeout(retryTimer)
    retryTimer = null
    const pending = probe
    probe = null
    pending?.abort()
  }

  function markBroken(): void {
    broken = true
    playAttempt++
    stopTicking()
    preloader.hold()
  }

  function fail(): void {
    update({ status: 'failed' })
  }

  function undecodable(source: Source): void {
    fail()
    for (const callback of undecodableCallbacks) callback(source)
  }

  function networkFailure(): void {
    // While paused there is no hurry. play() opens it again.
    if (!running()) return
    lostAt ??= Date.now()
    const delay = RETRY_DELAYS_MS[Math.min(retries++, RETRY_DELAYS_MS.length - 1)]!
    retryTimer = timers.setTimeout(() => {
      retryTimer = null
      tryAgain()
    }, delay)
  }

  function tryAgain(): void {
    if (lostAt === null || Date.now() - lostAt < KEEP_TRYING_MS) {
      reopen()
      return
    }
    cancelRecovery()
    markBroken()
    fail()
  }

  /**
   * An error code does not say whether the file or the network is at fault. By the standard,
   * "not supported" also means that nothing could be fetched, and Safari reports a failed
   * item, for any reason, as a decode error. So ask the server for one byte.
   */
  async function findCause(source: Source): Promise<void> {
    const controller = new AbortController()
    probe = controller
    const timeout = timers.setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS)
    let status = 0
    try {
      const response = await request(source.url, {
        cache: 'no-store',
        headers: { Range: 'bytes=0-0', 'X-Requested-With': 'XMLHttpRequest' },
        signal: controller.signal,
      })
      status = response.status
    } catch {
      // No answer.
    }
    timers.clearTimeout(timeout)
    if (probe !== controller) return
    probe = null
    // Nothing of the body is needed.
    controller.abort()
    if (status >= 200 && status < 300) undecodable(source)
    else if (status >= 400 && status < 500 && ![408, 425, 429].includes(status)) fail()
    else networkFailure()
  }

  function onError(): void {
    if (!current || broken || !audio.error) return
    const { code } = audio.error
    const { source, blobUrl } = current
    markBroken()
    if (blobUrl && code !== MEDIA_ERR_DECODE) {
      // The bytes are there, so it is the blob that does not work here.
      reopen()
      return
    }
    if (blobUrl) {
      undecodable(source)
      return
    }
    showWaiting()
    if (copy.blobUrl && running()) {
      reopen()
      return
    }
    if (code === MEDIA_ERR_DECODE || code === MEDIA_ERR_SRC_NOT_SUPPORTED) void findCause(source)
    else networkFailure()
  }

  function showWaiting(): void {
    if (running()) lostAt ??= Date.now()
    if (state.peek().status === 'playing') update({ status: 'stalled' })
  }

  function onOnline(): void {
    preloader.hurry()
    copy.hurry()
    if (!current || !running()) return
    const { status } = state.peek()
    const recovering = retryTimer !== null || probe !== null
    // A connection from before the change is dead, whatever the element still hopes for.
    const starved = !broken && !current.blobUrl && (status === 'stalled' || status === 'loading')
    if (!recovering && !starved) return
    retries = 0
    tryAgain()
  }

  // Watching the position. `waiting` and `stalled` also fire when nothing is wrong.

  function resetMotion(): void {
    moved = false
    stillTicks = 0
    silentTicks = 0
    movingTicks = 0
  }

  function observe(): void {
    if (!current || broken || startAt !== null || audio.readyState === HAVE_NOTHING) return
    const time = audio.currentTime
    const changed = time !== lastTime && !audio.seeking
    lastTime = time
    if (changed && running() && !audio.paused) {
      moved = true
      update({ status: 'playing', positionMs: Math.round(time * 1000) })
    } else {
      update({ positionMs: Math.round(time * 1000) })
    }
    timeSwitch()
  }

  function startTicking(): void {
    tickTimer ??= timers.setTimeout(tick, TICK_MS)
  }

  function stopTicking(): void {
    if (tickTimer !== null) timers.clearTimeout(tickTimer)
    tickTimer = null
    resetMotion()
  }

  // Counts ticks, not time, so a page that was frozen for an hour has not stalled for an hour.
  function tick(): void {
    tickTimer = null
    observe()
    startTicking()
    if (moved) {
      moved = false
      stillTicks = 0
      // From the network, silence counts while the buffer still plays: the connection may be dead.
      silentTicks = current?.blobUrl ? 0 : silentTicks + 1
      if (++movingTicks >= RECOVERED_TICKS) retries = 0
      lostAt = null
      const ahead = dataAhead()
      if (ahead === 'all') copy.hold()
      if (ahead === 'plenty' && copy.pending) copy.resume()
      else if (ahead !== 'little') preloader.resume()
      return
    }
    movingTicks = 0
    stillTicks++
    silentTicks++
    if (stillTicks >= STALL_TICKS) {
      showWaiting()
      preloader.hold()
      if (copy.blobUrl) {
        reopen()
        return
      }
    }
    if (stillTicks >= STALL_TICKS && silentTicks >= LOST_TICKS && audio.readyState < HAVE_FUTURE_DATA) {
      markBroken()
      networkFailure()
    }
  }

  /** How much of the current track is here already. */
  function dataAhead(): 'little' | 'plenty' | 'all' {
    if (current?.blobUrl) return 'all'
    const time = audio.currentTime
    const { buffered } = audio
    let ahead = 0
    for (let i = 0; i < buffered.length; i++) {
      if (buffered.start(i) <= time + 0.1 && buffered.end(i) > time) ahead = buffered.end(i) - time
    }
    const duration = knownDuration()
    if (duration !== null && time + ahead >= duration - 1) return 'all'
    const plenty = ahead >= AHEAD_S || (audio.networkState === NETWORK_IDLE && ahead >= AHEAD_IDLE_S)
    return plenty ? 'plenty' : 'little'
  }

  // Events. The element is shared by all sources, so an event may be left over from an earlier
  // one. Setting `src` resets the element, so each handler checks that its state fits the event.

  function on(type: string, handle: () => void): void {
    for (const element of [first, options.spare]) {
      // The one that does not play may be loading the next track, or ending the last one.
      element?.addEventListener(type, () => {
        if (element === audio) handle()
      })
    }
  }

  on('loadstart', releaseDiscarded)

  on('loadedmetadata', () => {
    if (!current || broken || audio.readyState === HAVE_NOTHING) return
    applyStart()
  })

  on('canplay', () => {
    if (!current || broken || audio.readyState < HAVE_FUTURE_DATA) return
    // Safari on iOS can drop a position that is set before this.
    applyStart()
    startAt = null
  })

  on('durationchange', () => {
    if (!current || broken || audio.readyState === HAVE_NOTHING) return
    update({ durationMs: Math.round((knownDuration() ?? 0) * 1000) })
  })

  on('timeupdate', observe)

  on('progress', () => {
    silentTicks = 0
  })

  on('playing', () => {
    if (!current || broken || audio.paused || audio.readyState === HAVE_NOTHING) return
    // Also when it was not asked for: iOS resumes by itself after a phone call.
    wanted = true
    interrupted = false
    startTicking()
    if (state.peek().status !== 'stalled') update({ status: 'playing' })
  })

  on('pause', () => {
    // A pause at the end comes just before `ended`.
    if (!current || broken || !audio.paused || audio.ended || !running()) return
    interrupted = true
    stopTicking()
    observe()
    update({ status: 'paused' })
  })

  on('ended', () => {
    if (!current || broken || !wanted || audio.readyState === HAVE_NOTHING) return
    // Not at the end any more: a seek came between the end and this event.
    const duration = knownDuration()
    if (!audio.ended && duration !== null && duration - audio.currentTime > 1) return
    finish()
  })

  on('error', onError)

  const network = options.network ?? window
  network.addEventListener('online', onOnline)

  return {
    state,

    load(source, { autoplay, startMs = 0 }) {
      const sameRow = current?.source.rowKey === source.rowKey
      let blobUrl: string | null = null
      let exact = lengthIsExact(source.mime)
      if (!sameRow) {
        gapless?.prepare(null)
        if (preloader.source?.url === source.url) {
          exact = preloader.exact || exact
          blobUrl = preloader.take()
        } else preloader.set(null)
      }
      wanted = autoplay
      if (!autoplay) {
        playAttempt++
        stopTicking()
      }
      replace(source, blobUrl, exact, Number.isFinite(startMs) ? Math.max(0, startMs) : 0)
    },

    setNext(source) {
      cancelSwitch()
      if (source?.url !== preloader.source?.url) gapless?.prepare(null)
      preloader.set(source)
    },

    play() {
      if (!current) return
      wanted = true
      interrupted = false
      lostAt = null
      if (broken) {
        retries = 0
        reopen()
        update({ status: 'loading' })
      } else if (audio.ended) {
        finish()
      } else {
        startPlayback()
        if (state.peek().status === 'paused') {
          update({ status: audio.readyState >= HAVE_FUTURE_DATA ? 'playing' : 'loading' })
        }
      }
    },

    pause() {
      if (!current) return
      wanted = false
      playAttempt++
      cancelRecovery()
      cancelSwitch()
      gapless?.silence()
      stopTicking()
      observe()
      audio.pause()
      if (state.peek().status !== 'failed') update({ status: 'paused' })
    },

    seek(ms) {
      if (!current || !Number.isFinite(ms)) return
      cancelSwitch()
      gapless?.silence()
      const seconds = clampToEnd(ms / 1000)
      if (broken || startAt !== null || audio.readyState === HAVE_NOTHING) {
        // open() and applyStart() take it from here.
        if (!broken) startAt = seconds
        update({ positionMs: Math.round(seconds * 1000) })
        return
      }
      audio.currentTime = seconds
      lastTime = audio.currentTime
      resetMotion()
      update({ positionMs: Math.round(lastTime * 1000) })
    },

    retryNow() {
      preloader.hurry()
      copy.hurry()
      if (current && running() && retryTimer !== null) tryAgain()
    },

    onEnding(callback) {
      endingCallbacks.push(callback)
    },
    onAdvance(callback) {
      advanceCallbacks.push(callback)
    },
    onEnd(callback) {
      endCallbacks.push(callback)
    },
    onUndecodable(callback) {
      undecodableCallbacks.push(callback)
    },
  }
}
