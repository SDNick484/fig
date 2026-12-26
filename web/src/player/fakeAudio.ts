// Test helper: an audio element that a test drives by hand. It is not part of the app.
//
// It follows the HTML standard where the player depends on it: setting `src` drops the events
// still in the queue, clears `error`, pauses, and rejects a waiting play() with an AbortError.
// Where browsers differ it takes the harder case: a position set before the metadata is known
// is lost, as in Safari on iOS.

const DATA = { nothing: 0, metadata: 1, current: 2, future: 3, enough: 4 } as const

interface Waiting { resolve: () => void; reject: (reason: DOMException) => void }

export class FakeAudio extends EventTarget {
  /** Every value given to `src`, oldest first. */
  readonly loads: string[] = []
  /** For every play(): the source, and the event being handled at the time, if any. */
  readonly plays: { src: string; during: string | null }[] = []
  /** Makes play() reject with a NotAllowedError, as a browser does without a tap. */
  refusePlay = false
  /** What canPlayType answers, by the exact string asked for. */
  playable: Record<string, CanPlayTypeResult> = {}

  preload = ''
  paused = true
  seeking = false
  readyState: number = DATA.nothing
  networkState = 0
  duration = NaN
  error: { code: number; message: string } | null = null
  volume = 1

  #src = ''
  #time = 0
  #ranges: [number, number][] = []
  #waiting: Waiting[] = []
  #load = 0
  #handling: string | null = null

  /** The fake in the type the player asks for. */
  get element(): HTMLAudioElement {
    return this as unknown as HTMLAudioElement
  }

  get src(): string {
    return this.#src
  }

  set src(url: string) {
    this.loads.push(url)
    this.#src = url
    this.#load++
    this.#time = 0
    this.#ranges = []
    this.paused = true
    this.seeking = false
    this.readyState = DATA.nothing
    this.networkState = 2
    this.duration = NaN
    this.error = null
    this.#settle(new DOMException('Interrupted by a new load', 'AbortError'))
    this.#queue('loadstart')
  }

  removeAttribute(name: string): void {
    if (name === 'src') this.#src = ''
  }

  /** Only as it is used: to empty the element after its source was taken away. */
  load(): void {
    this.#load++
    this.#time = 0
    this.paused = true
    this.readyState = DATA.nothing
    this.duration = NaN
    this.error = null
    this.#settle(new DOMException('Interrupted by a new load', 'AbortError'))
  }

  get currentTime(): number {
    return this.#time
  }

  set currentTime(seconds: number) {
    if (!Number.isFinite(seconds)) throw new TypeError('The value is not finite')
    if (this.readyState === DATA.nothing) return
    const end = Number.isNaN(this.duration) ? Infinity : this.duration
    this.#time = Math.min(Math.max(seconds, 0), end)
    this.#queue('timeupdate')
    // The standard fires `ended` for a seek to the very end, paused or not.
    if (this.ended) this.#queue('ended')
  }

  get ended(): boolean {
    return this.readyState > DATA.nothing && this.#time >= this.duration
  }

  get buffered(): TimeRanges {
    const ranges = this.#ranges
    return {
      length: ranges.length,
      start: (index) => ranges[index]![0],
      end: (index) => ranges[index]![1],
    }
  }

  play(): Promise<void> {
    this.plays.push({ src: this.#src, during: this.#handling })
    if (this.refusePlay) {
      return Promise.reject(new DOMException('Not allowed', 'NotAllowedError'))
    }
    if (this.error) return Promise.reject(new DOMException('No source', 'NotSupportedError'))
    if (this.ended) this.#time = 0
    this.paused = false
    const promise = new Promise<void>((resolve, reject) => {
      this.#waiting.push({ resolve, reject })
    })
    if (this.readyState >= DATA.future) this.#started()
    return promise
  }

  pause(): void {
    if (this.paused) return
    this.paused = true
    this.#queue('timeupdate')
    this.#queue('pause')
    this.#settle(new DOMException('Interrupted by pause()', 'AbortError'))
  }

  canPlayType(type: string): CanPlayTypeResult {
    return this.playable[type] ?? ''
  }

  // What a test makes happen.

  /** Fires an event and changes nothing else, such as one left over from an earlier source. */
  emit(type: string): void {
    const before = this.#handling
    this.#handling = type
    try {
      this.dispatchEvent(new Event(type))
    } finally {
      this.#handling = before
    }
  }

  /** The length becomes known. */
  metadata(seconds: number): void {
    this.duration = seconds
    this.readyState = DATA.metadata
    this.emit('durationchange')
    this.emit('loadedmetadata')
  }

  /** There is enough data to play, which starts it if play() was called. */
  canPlay(): void {
    this.readyState = DATA.enough
    this.emit('canplay')
    if (!this.paused) this.#started()
  }

  /** metadata() and canPlay(), and the events that follow. */
  async ready(seconds: number): Promise<void> {
    this.metadata(seconds)
    this.canPlay()
    await settled()
  }

  /** Data has arrived from the start up to this second. */
  buffer(seconds: number): void {
    this.#ranges = [[0, seconds]]
    this.emit('progress')
  }

  /** The browser has fetched all it wants for now. */
  suspend(): void {
    this.networkState = 1
    this.emit('suspend')
  }

  /** The position moves on, as it does while music is heard. */
  advance(seconds: number): void {
    this.#time += seconds
    this.emit('timeupdate')
  }

  /** The data has run out. The position stands still from here on. */
  starve(): void {
    this.readyState = DATA.current
    this.emit('waiting')
  }

  /** The browser pauses by itself, as for a phone call or unplugged headphones. */
  interrupt(): void {
    this.paused = true
    this.#settle(new DOMException('Interrupted by the browser', 'AbortError'))
    this.emit('pause')
  }

  /** The source plays to its end. */
  finish(): void {
    this.#time = this.duration
    this.paused = true
    this.emit('timeupdate')
    this.emit('pause')
    this.emit('ended')
  }

  /** The source fails with one of the MediaError codes. */
  fail(code: number): void {
    this.error = { code, message: '' }
    this.networkState = this.readyState === DATA.nothing ? 3 : 1
    if (code === MEDIA_ERROR.unsupported) {
      this.#settle(new DOMException('No supported source', 'NotSupportedError'))
    }
    this.emit('error')
  }

  #started(): void {
    this.#queue('playing')
    this.#settle(null)
  }

  #settle(reason: DOMException | null): void {
    for (const { resolve, reject } of this.#waiting.splice(0)) {
      if (reason) reject(reason)
      else resolve()
    }
  }

  #queue(type: string): void {
    const load = this.#load
    queueMicrotask(() => {
      if (load === this.#load) this.emit(type)
    })
  }
}

export const MEDIA_ERROR = { aborted: 1, network: 2, decode: 3, unsupported: 4 } as const

/** Waits until queued events and settled promises have been handled. Works with fake timers. */
export async function settled(): Promise<void> {
  for (let turn = 0; turn < 40; turn++) await Promise.resolve()
}
