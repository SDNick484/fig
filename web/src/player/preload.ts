import type { Source } from './engine'
import { fileLengthIsExact } from './gapless'

/** Larger files are played from the network, as they would take too much memory. */
export const MAX_PRELOAD_BYTES = 100 * 1024 * 1024

/** After a download broke off. The last delay is used from then on. */
const REST_MS = [1000, 2000, 4000, 8000, 15_000, 30_000]
/** A download that nothing arrives from is dead, although no error says so. */
const SILENCE_MS = 15_000

export interface PreloaderOptions {
  fetch: typeof fetch
  createObjectURL: (blob: Blob) => string
  revokeObjectURL: (url: string) => void
  timers: {
    setTimeout: (callback: () => void, ms: number) => number
    clearTimeout: (id: number) => void
  }
  /** The track is in memory now. */
  onHeld?: () => void
}

/** Goes on for as long as something arrives, and calls `alive` each time. */
async function readAll(response: Response, alive: () => void): Promise<Blob> {
  const reader = response.body?.getReader()
  if (!reader) return response.blob()
  const parts: Uint8Array<ArrayBuffer>[] = []
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return new Blob(parts)
    alive()
    parts.push(value)
  }
}

/** Holds one track at most, and downloads it in full when it is allowed to. */
export interface Preloader {
  readonly source: Source | null
  /** Once the track is in memory. */
  readonly blobUrl: string | null
  /** The browser's length for the track in memory can be trusted. */
  readonly exact: boolean
  /** The track is still to be downloaded. False when it is in memory, or cannot be had. */
  readonly pending: boolean
  /** Replaces the track. The same file keeps its download. */
  set(source: Source | null): void
  /** The network is free: start the download if it is still to be done. */
  resume(): void
  /** The network is back: the next resume() need not wait after a download that broke off. */
  hurry(): void
  /** The current track needs the network: drop an unfinished download until resume(). */
  hold(): void
  /**
   * Gives up the track. The answer is its blob URL, which the caller must release, or null if
   * it is not in memory and has to be played from its own URL.
   */
  take(): string | null
}

export function createPreloader(options: PreloaderOptions): Preloader {
  let source: Source | null = null
  let blobUrl: string | null = null
  let exact = false
  let download: AbortController | null = null
  let done = false // finished, refused, or too large: nothing more to do for this source
  let failures = 0
  let rest: number | null = null

  function hurry(): void {
    if (rest !== null) options.timers.clearTimeout(rest)
    rest = null
  }

  function hold(): void {
    download?.abort()
    download = null
  }

  function clear(): void {
    hold()
    hurry()
    failures = 0
    source = null
    blobUrl = null
    exact = false
    done = false
  }

  async function run({ url, mime, bytes }: Source, controller: AbortController): Promise<void> {
    let blob: Blob | null = null
    let trusted = false
    /** Nothing is wrong with the track, so it is worth another try. */
    let again = true
    let watchdog: number | null = null
    const calm = () => {
      if (watchdog !== null) options.timers.clearTimeout(watchdog)
      watchdog = null
    }
    const alive = () => {
      calm()
      watchdog = options.timers.setTimeout(() => controller.abort(), SILENCE_MS)
    }
    try {
      alive()
      const response = await options.fetch(url, {
        signal: controller.signal,
        // With this header Access answers 401 instead of sending a login page.
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        priority: 'low',
      })
      if (response.ok) blob = await readAll(response, alive)
      again = !response.ok && (response.status >= 500 || [408, 425, 429].includes(response.status))
      calm()
      if (blob?.size === bytes) trusted = await fileLengthIsExact(blob, mime)
    } catch {
      // Quiet on purpose: if the track is needed before the next try, it is played from its URL.
    }
    calm()
    if (download !== controller) return
    download = null
    if (blob?.size !== bytes) {
      controller.abort()
      if (again) {
        const delay = REST_MS[Math.min(failures++, REST_MS.length - 1)]!
        rest = options.timers.setTimeout(() => (rest = null), delay)
      } else done = true
      return
    }
    done = true
    blobUrl = options.createObjectURL(blob.slice(0, blob.size, mime))
    exact = trusted
    options.onHeld?.()
  }

  return {
    get source() {
      return source
    },
    get blobUrl() {
      return blobUrl
    },
    get exact() {
      return exact
    },
    get pending() {
      return source !== null && !done
    },
    set(next) {
      if (next && source?.url === next.url) {
        source = next
        return
      }
      if (blobUrl) options.revokeObjectURL(blobUrl)
      clear()
      source = next
    },
    resume() {
      if (!source || done || download || rest !== null) return
      if (source.bytes > MAX_PRELOAD_BYTES) {
        done = true
        return
      }
      download = new AbortController()
      void run(source, download)
    },
    hurry,
    hold,
    take() {
      const taken = blobUrl
      clear()
      return taken
    },
  }
}
