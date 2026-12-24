// Play events wait here, in browser storage, until the server accepts them (spec 6.3).
import type { PlayEvent } from '../api/types'

/** The part of browser storage that is used. Every method may throw. */
export type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

export interface Timers {
  set(run: () => void, ms: number): unknown
  clear(handle: unknown): void
}

export interface Page {
  window: EventTarget
  document: EventTarget & { readonly visibilityState: string }
}

export interface RequestInit {
  method: 'GET' | 'POST' | 'PUT'
  body?: unknown
  /** The profile for X-Fig-Profile, which need not be the one chosen now. */
  profileId: number
  keepalive?: boolean
}

/** Sends one API request. A failure rejects with an error that has the HTTP `status`. */
export type Request = (path: string, init: RequestInit) => Promise<unknown>

export interface OutboxOptions {
  storage: Store | null
  request: Request
  timers: Timers
  page: Page
}

interface Entry {
  profileId: number
  event: PlayEvent
}

const KEY = 'fig.outbox'
const BATCH = 50
const LIMIT = 5000
const FIRST_DELAY_MS = 5000
const MAX_DELAY_MS = 300_000

export class Outbox {
  /** Events this tab could not write to storage. */
  private unsaved: Entry[] = []
  /** Ids that are done with, in case storage cannot be written and still holds them. */
  private readonly done = new Set<string>()
  private timer: unknown = null
  private sending = false
  private failures = 0
  private disposed = false

  constructor(private readonly options: OutboxOptions) {
    options.page.document.addEventListener('visibilitychange', this.onVisibility)
    if (this.read().length) this.schedule(0)
  }

  add(event: PlayEvent, profileId: number): void {
    const entry = { profileId, event }
    if (!this.write([...this.read(), entry].slice(-LIMIT))) {
      this.unsaved = [...this.unsaved, entry].slice(-LIMIT)
    }
    // While waiting to try again, the new event waits too.
    if (!this.failures) this.schedule(0)
  }

  dispose(): void {
    this.disposed = true
    this.cancel()
    this.options.page.document.removeEventListener('visibilitychange', this.onVisibility)
  }

  private readonly onVisibility = (): void => {
    if (this.options.page.document.visibilityState !== 'visible') return
    this.failures = 0
    this.cancel()
    this.schedule(0)
  }

  private schedule(ms: number): void {
    if (this.disposed || this.sending || this.timer !== null) return
    this.timer = this.options.timers.set(() => {
      this.timer = null
      void this.send()
    }, ms)
  }

  private cancel(): void {
    if (this.timer !== null) this.options.timers.clear(this.timer)
    this.timer = null
  }

  private async send(): Promise<void> {
    const all = this.read()
    const first = all[0]
    if (!first) return
    const batch = all.filter((e) => e.profileId === first.profileId).slice(0, BATCH)
    this.sending = true
    let progressed = false
    try {
      progressed = await this.post(batch)
    } catch (error) {
      // 400 says the batch can never succeed. Find the events it refuses.
      if (status(error) === 400) progressed = await this.postEach(batch)
    }
    this.sending = false
    if (progressed) {
      this.failures = 0
      if (this.read().length) this.schedule(0)
    } else {
      const delay = Math.min(MAX_DELAY_MS, FIRST_DELAY_MS * 2 ** this.failures)
      this.failures++
      this.schedule(delay)
    }
  }

  /** Whether any event was accepted. */
  private async post(batch: Entry[]): Promise<boolean> {
    const first = batch[0]
    if (!first) return false
    const answer = await this.options.request('/api/events', {
      method: 'POST',
      body: { events: batch.map((e) => e.event) },
      profileId: first.profileId,
    })
    const accepted = (answer as { accepted?: unknown } | null | undefined)?.accepted
    if (!Array.isArray(accepted)) return false
    const ids = batch.map((e) => e.event.id).filter((id) => accepted.includes(id))
    this.remove(ids)
    return ids.length > 0
  }

  /** False when it had to stop, which keeps the rest. */
  private async postEach(batch: Entry[]): Promise<boolean> {
    for (const entry of batch) {
      try {
        if (!(await this.post([entry]))) return false
      } catch (error) {
        if (status(error) !== 400) return false
        this.remove([entry.event.id])
      }
    }
    return true
  }

  private remove(ids: string[]): void {
    for (const id of ids) this.done.add(id)
    this.unsaved = this.unsaved.filter((e) => !this.done.has(e.event.id))
    this.write(this.read())
  }

  // Storage is shared between tabs, so every change reads, changes, and writes it without
  // an await in between, and nothing read earlier is ever written back.
  private read(): Entry[] {
    let stored: Entry[] = []
    try {
      const parsed: unknown = JSON.parse(this.options.storage?.getItem(KEY) ?? '[]')
      if (Array.isArray(parsed)) stored = parsed.filter(isEntry)
    } catch {
      // Unreadable or damaged: there is only what is in memory.
    }
    const ids = new Set(stored.map((e) => e.event.id))
    return [...stored, ...this.unsaved.filter((e) => !ids.has(e.event.id))]
      .filter((e) => !this.done.has(e.event.id))
      .slice(-LIMIT)
  }

  private write(entries: Entry[]): boolean {
    const { storage } = this.options
    if (!storage) return false
    try {
      // What cannot be read back is not kept.
      storage.getItem(KEY)
      storage.setItem(KEY, JSON.stringify(entries))
    } catch {
      return false
    }
    this.unsaved = []
    return true
  }
}

function status(error: unknown): unknown {
  return (error as { status?: unknown } | null | undefined)?.status
}

function isEntry(value: unknown): value is Entry {
  const entry = value as Partial<Entry> | null
  return typeof entry?.profileId === 'number' && typeof entry.event?.id === 'string'
}
