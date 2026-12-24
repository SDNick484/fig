const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
const date = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const exact = new Intl.DateTimeFormat(undefined, { dateStyle: 'full', timeStyle: 'short' })

/** The number of the local calendar day. */
const dayNumber = (of: Date) => Date.UTC(of.getFullYear(), of.getMonth(), of.getDate()) / 86_400_000

/** "today", "yesterday", or the date. `seconds` is Unix time. */
export function day(seconds: number, now = new Date()): string {
  const then = new Date(seconds * 1000)
  const ago = dayNumber(then) - dayNumber(now)
  return ago === 0 || ago === -1 ? relative.format(ago, 'day') : date.format(then)
}

export function exactTime(seconds: number): string {
  return exact.format(new Date(seconds * 1000))
}

export function length(ms: number): string {
  const seconds = Math.round(ms / 1000)
  const two = (n: number) => String(n).padStart(2, '0')
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  return hours
    ? `${hours}:${two(minutes)}:${two(seconds % 60)}`
    : `${minutes}:${two(seconds % 60)}`
}

export const times = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
