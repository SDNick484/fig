// What the lab pages have in common: a log that outlives the page, and a way to copy it.
// Plain DOM and no framework, so nothing sits between an event and play().

const LOG_LIMIT = 3000

export const MEDIA_EVENTS = [
  'loadstart', 'progress', 'suspend', 'abort', 'error', 'emptied', 'stalled', 'loadedmetadata',
  'loadeddata', 'canplay', 'canplaythrough', 'playing', 'waiting', 'seeking', 'seeked', 'ended',
  'durationchange', 'timeupdate', 'play', 'pause', 'ratechange', 'volumechange',
]

export interface Clock {
  perfNow: () => number
  dateNow: () => number
}

interface Entry {
  date: number
  perf: number
  text: string
  // Set on the lines the page reads back.
  started?: string
  result?: { id: string; lines: string[] }
}

export type Book = ReturnType<typeof openLog>

export type Child = Node | string

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<HTMLElementTagNameMap[K]> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = Object.assign(document.createElement(tag), props)
  node.append(...children)
  return node
}

export function tap(label: string, onClick: () => void, props: Partial<HTMLButtonElement> = {}) {
  const node = el('button', { type: 'button', textContent: label, ...props })
  node.addEventListener('click', onClick)
  return node
}

/** The log of one page, kept in the browser's storage under this key. */
export function openLog(key: string, clock: Clock) {
  const entries = load()

  function load(): Entry[] {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
      return Array.isArray(saved) ? (saved as Entry[]) : []
    } catch {
      return []
    }
  }

  function log(text: string, extra: Partial<Entry> = {}): void {
    entries.push({ date: clock.dateNow(), perf: Math.round(clock.perfNow()), text, ...extra })
    if (entries.length > LOG_LIMIT) entries.splice(0, entries.length - LOG_LIMIT)
    try {
      // Written each time: a page killed in the background gets no chance later.
      localStorage.setItem(key, JSON.stringify(entries))
    } catch {
      // Storage is full or refused. The log in memory is still complete.
    }
  }

  function lastResult(id: string): string[] | undefined {
    for (let at = entries.length - 1; at >= 0; at--) {
      const result = entries[at]?.result
      if (result?.id === id) return result.lines
    }
    return undefined
  }

  /** The case that began last and never reported a result. */
  function interrupted(): string | undefined {
    for (let at = entries.length - 1; at >= 0; at--) {
      const entry = entries[at]
      if (entry?.result) return undefined
      if (entry?.started !== undefined) return entry.started
    }
    return undefined
  }

  function clear(): void {
    entries.length = 0
    log('results cleared')
  }

  const lines = () =>
    entries.map((entry) => `${new Date(entry.date).toISOString()} perf=${entry.perf} ${entry.text}`)

  return { log, lastResult, interrupted, clear, lines }
}

const standalone = () =>
  (navigator as { standalone?: boolean }).standalone === true ||
  window.matchMedia?.('(display-mode: standalone)').matches === true

export const about = (version: number) => [
  `Version ${version}`,
  `Browser: ${navigator.userAgent}`,
  `Home screen app: ${standalone() ? 'yes' : 'no'}`,
]

/** Plain HTTP has no clipboard API, so the text is also shown, selected, to copy by hand. */
export function copyControls(report: () => string, onClear: () => void): HTMLElement {
  const out = el('div')
  let armed = false
  const clear = tap('Clear results', () => {
    if (!armed) {
      armed = true
      clear.textContent = 'Tap again to clear'
      return
    }
    onClear()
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
