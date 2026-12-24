import type { Source } from './engine'
import { fileLengthIsExact } from './gapless'

/** Larger files are played from the network, as they would take too much memory. */
export const MAX_PRELOAD_BYTES = 100 * 1024 * 1024

export interface PreloaderOptions {
  fetch: typeof fetch
  createObjectURL: (blob: Blob) => string
  revokeObjectURL: (url: string) => void
  /** The track is in memory now. */
  onHeld?: () => void
}

/** Holds the next track, one at most, and downloads it in full when it is allowed to. */
export interface Preloader {
  readonly source: Source | null
  /** Once the track is in memory. */
  readonly blobUrl: string | null
  /** The browser's length for the track in memory can be trusted. */
  readonly exact: boolean
  /** Replaces the track. The same file keeps its download. */
  set(source: Source | null): void
  /** The network is free: start the download if it is still to be done. */
  resume(): void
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
  let done = false // finished, failed, or too large: nothing more to do for this source

  function hold(): void {
    download?.abort()
    download = null
  }

  function clear(): void {
    hold()
    source = null
    blobUrl = null
    exact = false
    done = false
  }

  async function run({ url, mime, bytes }: Source, controller: AbortController): Promise<void> {
    let blob: Blob | null = null
    let trusted = false
    try {
      const response = await options.fetch(url, {
        signal: controller.signal,
        // With this header Access answers 401 instead of sending a login page.
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        priority: 'low',
      })
      if (response.ok) blob = await response.blob()
      if (blob?.size === bytes) trusted = await fileLengthIsExact(blob, mime)
    } catch {
      // Quiet on purpose: the track is then played from its URL.
    }
    if (download !== controller) return
    download = null
    done = true
    if (blob?.size !== bytes) {
      controller.abort()
      return
    }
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
      if (!source || done || download) return
      if (source.bytes > MAX_PRELOAD_BYTES) {
        done = true
        return
      }
      download = new AbortController()
      void run(source, download)
    },
    hold,
    take() {
      const taken = blobUrl
      clear()
      return taken
    },
  }
}
