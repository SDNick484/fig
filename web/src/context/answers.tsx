import { useEffect, useRef, useState } from 'preact/hooks'
import { api } from '../api/client'
import { layoutKind, visiblePane } from '../layout/panes'
import './answers.css'

// What the Lyrics and Wiki tabs share: answers about a song, kept for the
// session, and the states around them.

const MOST_KEPT = 100
const SLOW_MS = 200
const RETRY_MS = 60_000

const kept = new Map<string, unknown>()
const asking = new Map<string, Promise<unknown>>()

/** For tests. */
export function clearAnswers(): void {
  kept.clear()
  asking.clear()
}

const busy = (answer: unknown) => (answer as { status?: string } | undefined)?.status === 'later'

/** One request at a time for a key. Every answer is kept, except "later". */
function ask(key: string, path: string): Promise<unknown> {
  let request = asking.get(key)
  if (!request) {
    request = api<unknown>(path)
      .then((answer) => {
        if (!busy(answer)) {
          kept.set(key, answer)
          if (kept.size > MOST_KEPT) kept.delete(kept.keys().next().value!)
        }
        return answer
      })
      .finally(() => asking.delete(key))
    asking.set(key, request)
  }
  return request
}

/** Whether the Context pane is in view, on a page that is visible. */
export function useShown(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden')
  useEffect(() => {
    const follow = () => setVisible(document.visibilityState !== 'hidden')
    follow()
    document.addEventListener('visibilitychange', follow)
    return () => document.removeEventListener('visibilitychange', follow)
  }, [])
  const pane = visiblePane.value
  const inView =
    layoutKind.value === 'phone' ? pane === 'context' : pane !== 'collection' && pane !== 'playlists'
  return visible && inView
}

export interface Answer<T> {
  answer: T | undefined
  failed: boolean
  /** Still waiting, and for long enough to say so. */
  slow: boolean
  retry: () => void
}

/**
 * The answer for `key`, asked for at `path` while the tab is shown. A null key
 * asks for nothing. Only the answer for the present key is ever returned.
 */
export function useAnswer<T>(key: string | null, path: string, shown: boolean): Answer<T> {
  const [result, setResult] = useState<{ key: string; answer?: T } | null>(null)
  const [slowKey, setSlowKey] = useState<string | null>(null)
  const retried = useRef(new Set<string>())
  const mine = result?.key === key ? result : null
  const answer = key === null ? undefined : ((kept.get(key) as T | undefined) ?? mine?.answer)
  const failed = answer === undefined && mine !== null
  const wanted = key !== null && shown && answer === undefined && !failed
  const later = busy(answer)

  const retry = () => {
    setResult(null)
    setSlowKey(null)
  }

  useEffect(() => {
    if (!wanted || key === null) return
    let latest = true
    const timer = setTimeout(() => setSlowKey(key), SLOW_MS)
    void ask(key, path)
      .then(
        (got) => latest && setResult({ key, answer: got as T }),
        () => latest && setResult({ key }),
      )
      .finally(() => clearTimeout(timer))
    return () => {
      latest = false
      clearTimeout(timer)
    }
  }, [key, path, wanted])

  // Once by itself, a minute after the service said it was busy.
  useEffect(() => {
    if (!later || !shown || key === null || retried.current.has(key)) return
    const timer = setTimeout(() => {
      retried.current.add(key)
      setResult(null)
      setSlowKey(null)
    }, RETRY_MS)
    return () => clearTimeout(timer)
  }, [later, shown, key])

  return { answer, failed, slow: answer === undefined && !failed && slowKey === key, retry }
}

/** What is shown in place of an answer: loading, busy, or failed. */
export function Waiting({ of, what }: { of: Answer<{ status: string }>; what: string }) {
  const later = of.answer?.status === 'later'
  if (later || of.failed) {
    return (
      <div class="fig-answer" role="status">
        <p>
          {later
            ? 'The service is busy. Try again in a little while.'
            : `The ${what} could not be loaded.`}
        </p>
        <button type="button" class="fig-button" onClick={of.retry}>
          Retry
        </button>
      </div>
    )
  }
  return of.slow ? <p class="fig-empty">Loading…</p> : null
}
