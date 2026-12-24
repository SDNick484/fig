import { useCallback, useEffect, useRef, useState } from 'preact/hooks'
import { ApiError } from '../api/client'
import { coversOpen } from '../layout/panes'
import { messageOf } from '../profiles/current'
import { useLate } from '../profiles/parts'
import { fetchStatus, startScan, type LibraryStatus } from './library'

const POLL_MS = 2000
/** How many times to look for a requested scan that has not begun. */
const PATIENCE = 30
const SHOWN_ERRORS = 50

export function LibrarySection() {
  const [status, setStatus] = useState<LibraryStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [requested, setRequested] = useState(false)
  const latest = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  // Set while a requested scan has not shown its result: the scan before it.
  const waiting = useRef<{ since: number | null; tries: number } | null>(null)
  const late = useLate(!status && !error)

  const look = useCallback(async function look() {
    const mine = ++latest.current
    clearTimeout(timer.current)
    setError(null)
    try {
      const next = await fetchStatus()
      if (mine !== latest.current) return
      setStatus(next)
      const wait = waiting.current
      if (wait && next.state !== 'scanning') {
        const done = (next.lastScan?.finishedAt ?? null) !== wait.since
        if (done || next.state === 'unavailable' || ++wait.tries >= PATIENCE) {
          waiting.current = null
          setRequested(false)
        }
      }
      if (next.state === 'scanning' || waiting.current) {
        timer.current = window.setTimeout(() => void look(), POLL_MS)
      }
    } catch (failure) {
      if (mine === latest.current) setError(messageOf(failure))
    }
  }, [])

  useEffect(() => {
    void look()
    return () => {
      latest.current += 1
      clearTimeout(timer.current)
    }
  }, [look])

  const scan = async () => {
    setRequested(true)
    setError(null)
    waiting.current = { since: status?.lastScan?.finishedAt ?? null, tries: 0 }
    try {
      await startScan()
    } catch (failure) {
      // 202 has no body to read, which is not a failure.
      if (!(failure instanceof ApiError && failure.status === 202)) {
        waiting.current = null
        setRequested(false)
        setError(messageOf(failure))
        return
      }
    }
    await look()
  }

  const last = status?.lastScan
  const busy = requested || status?.state === 'scanning'
  return (
    <section class="fig-box" aria-labelledby="fig-settings-library">
      <h3 class="fig-box-head" id="fig-settings-library">
        Library
      </h3>
      <div class="fig-box-body">
        {late && <p role="status">Loading the library status…</p>}
        {error && (
          <>
            <p role="alert">The library could not be reached. {error}</p>
            <button type="button" class="fig-button" onClick={() => void look()}>
              Retry
            </button>
          </>
        )}
        {status && (
          <>
            {status.trackCount !== null && (
              <p>
                {status.trackCount.toLocaleString('en-US')}{' '}
                {status.trackCount === 1 ? 'track' : 'tracks'}
              </p>
            )}
            {status.state === 'unavailable' && (
              <p>The music folder cannot be read. The library is kept as it was.</p>
            )}
            <p role="status">
              {status.state === 'scanning' ? 'Scanning now.' : requested ? 'Scan requested.' : ''}
            </p>
            {last ? (
              <>
                <p>
                  Last scan
                  {last.finishedAt !== null && `: ${new Date(last.finishedAt * 1000).toLocaleString()}`}
                </p>
                <p>
                  {last.added} added, {last.changed} changed, {last.moved} moved, {last.missing}{' '}
                  missing
                </p>
                {last.errors.length > 0 && (
                  <>
                    <p>
                      {last.errors.length} {last.errors.length === 1 ? 'error' : 'errors'}
                    </p>
                    <ul class="fig-settings-errors">
                      {last.errors.slice(0, SHOWN_ERRORS).map((one, at) => (
                        <li key={at}>
                          <span class="fig-settings-path">{one.path}</span>
                          <span>{one.message}</span>
                        </li>
                      ))}
                    </ul>
                    {last.errors.length > SHOWN_ERRORS && (
                      <p>and {last.errors.length - SHOWN_ERRORS} more</p>
                    )}
                  </>
                )}
              </>
            ) : (
              <p>No scan has finished yet.</p>
            )}
          </>
        )}
        <button type="button" class="fig-button" disabled={busy} onClick={() => void scan()}>
          Scan now
        </button>
        <button type="button" class="fig-button" onClick={() => (coversOpen.value = {})}>
          Covers
        </button>
      </div>
    </section>
  )
}
