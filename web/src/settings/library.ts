import { api } from '../api/client'

// GET /api/library/status, read with care: a field that is missing or strange
// takes a plain value, and fields this does not know are ignored.

export interface LibraryStatus {
  state: 'idle' | 'scanning' | 'unavailable'
  trackCount: number | null
  lastScan: {
    finishedAt: number | null
    added: number
    changed: number
    moved: number
    missing: number
    errors: { path: string; message: string }[]
  } | null
}

type Fields = Record<string, unknown>

const fields = (value: unknown): Fields | null =>
  typeof value === 'object' && value !== null ? (value as Fields) : null
const number = (value: unknown): number | null => (typeof value === 'number' ? value : null)
const text = (value: unknown): string => (typeof value === 'string' ? value : '')

export function readStatus(value: unknown): LibraryStatus {
  const answer = fields(value) ?? {}
  const scan = fields(answer.lastScan)
  const errors = Array.isArray(scan?.errors) ? (scan.errors as unknown[]) : []
  return {
    state: answer.state === 'scanning' || answer.state === 'unavailable' ? answer.state : 'idle',
    trackCount: number(answer.trackCount),
    lastScan: scan && {
      finishedAt: number(scan.finishedAt),
      added: number(scan.added) ?? 0,
      changed: number(scan.changed) ?? 0,
      moved: number(scan.moved) ?? 0,
      missing: number(scan.missing) ?? 0,
      errors: errors.map((one) => ({
        path: text(fields(one)?.path),
        message: text(fields(one)?.message),
      })),
    },
  }
}

export const fetchStatus = async () => readStatus(await api<unknown>('/api/library/status'))

export const startScan = () => api<unknown>('/api/library/scan', { method: 'POST' })
