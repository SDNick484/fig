// POST /api/stream/{id}/prepare: asks for a track, and polls until the server has it.
import type { Request } from '../listening/outbox'
import type { DeviceSettings } from './commands'
import type { Source } from './engine'

export interface PrepareBody {
  playable: string[]
  quality: DeviceSettings['quality']
  next: boolean
}

export type Prepared =
  | { kind: 'ready'; source: Omit<Source, 'rowKey'> }
  /** The file is gone. */
  | { kind: 'missing' }
  /** This track cannot be had, however often it is asked for. */
  | { kind: 'failed' }
  /** Nothing is wrong with the track: the server cannot be reached, or cannot answer now. */
  | { kind: 'unavailable'; message: string }
  | { kind: 'login' }
  /** Another request has taken over. */
  | { kind: 'unwanted' }

const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 15_000]
const POLL_MS = 500

export interface PrepareOptions {
  request: Request
  profileId: number
  wait: (ms: number) => Promise<void>
  /** Asked after every wait. Once it is false, nothing more is sent. */
  wanted: () => boolean
  /** A request failed, and is being tried again. */
  onTrouble?: (message: string) => void
  /** Asked when it has been tried for a while: go on, because there is nothing else to hear. */
  patient?: () => boolean
  /** It is too long ago that anyone asked for it. */
  late?: () => boolean
}

function readAnswer(trackId: number, answer: unknown): Prepared | { kind: 'pending'; ms: number } {
  const { status, url, mime, bytes, retryAfterMs } = (answer ?? {}) as Record<string, unknown>
  if (status === 'pending') {
    const ms = typeof retryAfterMs === 'number' && retryAfterMs > 0 ? retryAfterMs : POLL_MS
    return { kind: 'pending', ms }
  }
  if (status === 'ready' && typeof url === 'string' && typeof mime === 'string') {
    return { kind: 'ready', source: { trackId, url, mime, bytes: typeof bytes === 'number' ? bytes : 0 } }
  }
  return { kind: 'failed' }
}

function readError(error: unknown): Prepared {
  const { status, code, message } = (error ?? {}) as { status?: unknown; code?: unknown; message?: unknown }
  if (code === 'login_needed' || status === 401) return { kind: 'login' }
  if (status === 404) return { kind: 'missing' }
  if (typeof status === 'number' && (status === 0 || status >= 500 || [408, 425, 429].includes(status))) {
    return { kind: 'unavailable', message: String(message) }
  }
  return { kind: 'failed' }
}

export async function prepare(
  trackId: number,
  body: PrepareBody,
  { request, profileId, wait, wanted, onTrouble, patient, late }: PrepareOptions,
): Promise<Prepared> {
  for (let failures = 0; ; ) {
    let result: ReturnType<typeof readAnswer>
    try {
      const init = { method: 'POST', body, profileId } as const
      result = readAnswer(trackId, await request(`/api/stream/${trackId}/prepare`, init))
      failures = 0
    } catch (error) {
      result = readError(error)
    }
    if (!wanted()) return { kind: 'unwanted' }
    if (result.kind === 'pending') {
      await wait(result.ms)
    } else if (result.kind === 'unavailable') {
      const delay = RETRY_DELAYS_MS[failures++] ?? (patient?.() ? RETRY_DELAYS_MS.at(-1) : undefined)
      if (delay === undefined || late?.()) return result
      onTrouble?.(result.message)
      await wait(delay)
      if (wanted() && late?.()) return result
    } else {
      return result
    }
    if (!wanted()) return { kind: 'unwanted' }
  }
}
