// The working state of one profile on this device (spec 6.2): in browser storage at once,
// and copied to the server, because Safari may clear browser storage after a week.
import type { Page, Request, Store, Timers } from './outbox'

export interface DeviceStateOptions<T> {
  storage: Store | null
  request: Request
  timers: Timers
  page: Page
  /** The time in milliseconds since 1970. */
  now(): number
  /** The state in a saved value, or null when it is damaged. */
  validate(value: unknown): T | null
  /** The state when there is no usable copy. */
  empty(): T
  /** A copy for the server with less in it, or null if there is nothing to leave out. */
  smaller?(state: T): T | null
}

const PATH = '/api/device/state'
const INTERVAL_MS = 10_000
/** Browsers refuse keepalive bodies above this, counting all that are on their way. */
const KEEPALIVE_BYTES = 64 * 1024
/** The server refuses more (MOST_BYTES in src/fig/api/device.py). */
const SERVER_BYTES = 1024 * 1024

/** Whether the server takes it. A character is at most three bytes. */
const fits = (body: string): boolean =>
  body.length * 3 <= SERVER_BYTES || new TextEncoder().encode(body).length <= SERVER_BYTES

/** What the server does not have yet, for one profile. */
interface Pending {
  /** The request body, fixed when saved. */
  body: string
  lastPut: number
  timer: unknown
  inFlight: boolean
  /** The body the server has, or that a keepalive request is taking there. */
  covered: string | null
}

export class DeviceState<T> {
  /** The latest of this session, kept also when storage cannot be used. */
  private readonly memory = new Map<number, string>()
  /** Profiles whose copy in storage is older than the one in memory. */
  private readonly stale = new Set<number>()
  private readonly pending = new Map<number, Pending>()
  private closing = false
  private disposed = false

  constructor(private readonly options: DeviceStateOptions<T>) {
    options.page.window.addEventListener('pagehide', this.onPageHide)
    options.page.window.addEventListener('pageshow', this.onPageShow)
    options.page.document.addEventListener('visibilitychange', this.onVisibility)
  }

  /**
   * The copy in browser storage, or else the server's. Never fails: without a usable copy
   * it gives the empty state.
   */
  async load(profileId: number): Promise<T> {
    const local = this.local(profileId)
    if (local !== null) return local
    let remote: T | null = null
    try {
      const answer = await this.options.request(PATH, { method: 'GET', profileId })
      remote = this.unwrap((answer as { state?: unknown } | null | undefined)?.state)
    } catch {
      // No server copy to be had.
    }
    // A save made in the meantime is newer than what the server had.
    return this.local(profileId) ?? remote ?? this.options.empty()
  }

  save(profileId: number, state: T): void {
    // The time says which of two copies is newer.
    const savedAt = Math.floor(this.options.now() / 1000)
    const envelope = JSON.stringify({ savedAt, data: state })
    this.memory.set(profileId, envelope)
    this.store(profileId, envelope)

    const pending = this.pending.get(profileId) ?? {
      body: '',
      lastPut: -Infinity,
      timer: null,
      inFlight: false,
      covered: null,
    }
    pending.body = `{"state":${envelope}}`
    if (!fits(pending.body)) {
      const smaller = this.options.smaller?.(state)
      if (smaller) pending.body = JSON.stringify({ state: { savedAt, data: smaller } })
    }
    this.pending.set(profileId, pending)
    if (this.closing) this.flush()
    else this.schedule(profileId, pending)
  }

  /** Sends what the server lacks now, in requests that outlive the page. */
  flush(): void {
    let room = KEEPALIVE_BYTES
    for (const [profileId, pending] of this.pending) {
      // pagehide and visibilitychange both come when a page closes.
      if (pending.covered === pending.body) continue
      const size = new TextEncoder().encode(pending.body).length
      // Too large: an ordinary request still gets through while the page is only hidden,
      // and browser storage has the state if the page is closing.
      const keepalive = size <= room
      if (keepalive) {
        room -= size
        pending.covered = pending.body
      } else if (pending.inFlight) {
        continue
      }
      void this.put(profileId, pending, keepalive)
    }
  }

  dispose(): void {
    this.disposed = true
    for (const pending of this.pending.values()) this.cancel(pending)
    this.options.page.window.removeEventListener('pagehide', this.onPageHide)
    this.options.page.window.removeEventListener('pageshow', this.onPageShow)
    this.options.page.document.removeEventListener('visibilitychange', this.onVisibility)
  }

  private readonly onPageHide = (): void => {
    this.closing = true
    this.flush()
  }

  private readonly onPageShow = (): void => {
    this.closing = false
  }

  private readonly onVisibility = (): void => {
    if (this.options.page.document.visibilityState === 'hidden') this.flush()
  }

  private schedule(profileId: number, pending: Pending): void {
    if (this.disposed || pending.inFlight || pending.timer !== null) return
    const wait = pending.lastPut + INTERVAL_MS - this.options.now()
    if (wait <= 0) {
      void this.put(profileId, pending, false)
      return
    }
    pending.timer = this.options.timers.set(() => {
      pending.timer = null
      void this.put(profileId, pending, false)
    }, wait)
  }

  private cancel(pending: Pending): void {
    if (pending.timer !== null) this.options.timers.clear(pending.timer)
    pending.timer = null
  }

  private async put(profileId: number, pending: Pending, keepalive: boolean): Promise<void> {
    this.cancel(pending)
    const { body } = pending
    pending.inFlight = true
    pending.lastPut = this.options.now()
    let settled = true
    try {
      await this.options.request(PATH, {
        method: 'PUT',
        body: JSON.parse(body) as unknown,
        profileId,
        keepalive,
      })
    } catch (error) {
      const status = (error as { status?: unknown } | null | undefined)?.status
      // 400 and 413 refuse this state for good. Anything else may pass.
      settled = status === 400 || status === 413
      if (pending.covered === body) pending.covered = null
    }
    pending.inFlight = false
    // An entry stays after it is sent, so that the next save keeps to the interval.
    if (pending.body !== body) this.schedule(profileId, pending)
    else if (settled) pending.covered = body
    else this.schedule(profileId, pending)
  }

  private local(profileId: number): T | null {
    for (const raw of [this.stored(profileId), this.memory.get(profileId)]) {
      if (raw === undefined || raw === null) continue
      try {
        const state = this.unwrap(JSON.parse(raw))
        if (state !== null) return state
      } catch {
        // Damaged: try the next copy.
      }
    }
    return null
  }

  private unwrap(envelope: unknown): T | null {
    const data = (envelope as { data?: unknown } | null | undefined)?.data
    return data === undefined ? null : this.options.validate(data)
  }

  private stored(profileId: number): string | null {
    if (this.stale.has(profileId)) return null
    try {
      return this.options.storage?.getItem(key(profileId)) ?? null
    } catch {
      return null
    }
  }

  private store(profileId: number, envelope: string): void {
    const { storage } = this.options
    if (!storage) return
    try {
      storage.setItem(key(profileId), envelope)
      this.stale.delete(profileId)
    } catch {
      this.stale.add(profileId)
      try {
        // Without the old copy, the next visit takes the server's.
        storage.removeItem(key(profileId))
      } catch {
        // Storage cannot be used at all.
      }
    }
  }
}

function key(profileId: number): string {
  return `fig.state.${profileId}`
}
