import { useCallback, useEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import { coversOpen } from '../layout/panes'
import { messageOf } from '../profiles/current'
import { useLate } from '../profiles/parts'
import { fetchStatus, startScan, type LibraryStatus } from './library'

const POLL_MS = 2000
/** How many times to look for a requested scan that has not begun. */
const PATIENCE = 30
const SHOWN_ERRORS = 50
const SIMILAR = '/api/similar/settings'

interface SimilarSettings {
  similarArtists: boolean
  disabled: boolean // providers are off
}

// One request at a time, also after the screen was closed and opened again: saves arrive in
// the order they were made, and a look cannot bring back the value from before a save.
let queue: Promise<unknown> = Promise.resolve()

function similarSettings(change?: boolean): Promise<SimilarSettings> {
  const answer = queue.then(async () => {
    const got = await api<SimilarSettings>(
      SIMILAR,
      change === undefined ? {} : { method: 'PUT', body: { similarArtists: change } },
    )
    if (typeof got?.similarArtists !== 'boolean') {
      throw new ApiError('bad_response', 200, 'The server sent an answer that cannot be read')
    }
    return got
  })
  queue = answer.catch(() => {})
  return answer
}

/** The switch for similar artists, which holds for the whole house. */
function SimilarArtists() {
  const [saved, setSaved] = useState<SimilarSettings | null>(null)
  const [wanted, setWanted] = useState<boolean | null>(null) // while a save runs
  const [loadError, setLoadError] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const latest = useRef(0)
  const late = useLate(!saved && !loadError)

  const load = useCallback(async () => {
    setLoadError(null)
    try {
      setSaved(await similarSettings())
    } catch (error) {
      setLoadError(messageOf(error))
    }
  }, [])

  useEffect(() => void load(), [load])

  const choose = async (on: boolean) => {
    const mine = ++latest.current
    setWanted(on)
    setFailure(null)
    try {
      setSaved(await similarSettings(on))
    } catch (error) {
      if (mine === latest.current) setFailure(messageOf(error))
    }
    // The box shows what the server has, once no later change is on its way.
    if (mine === latest.current) setWanted(null)
  }

  return (
    <fieldset class="fig-settings-group">
      <legend>Similar songs</legend>
      {late && <p role="status">Loading the similar artists setting…</p>}
      {loadError && (
        <>
          <p role="alert">The similar artists setting could not be loaded. {loadError}</p>
          <button type="button" class="fig-button" onClick={() => void load()}>
            Retry
          </button>
        </>
      )}
      {saved && (
        <>
          <label class="fig-settings-choice">
            <input
              type="checkbox"
              checked={wanted ?? saved.similarArtists}
              disabled={saved.disabled}
              aria-describedby={`fig-settings-similar-sent${saved.disabled ? ' fig-settings-similar-off' : ''}`}
              onChange={(event) => void choose(event.currentTarget.checked)}
            />
            Use similar artists from ListenBrainz
          </label>
          {saved.disabled && (
            <p id="fig-settings-similar-off">
              Online lookups are turned off on this server (FIG_PROVIDERS_ENABLED), so this
              cannot be used.
            </p>
          )}
          <p id="fig-settings-similar-sent" class="fig-settings-note">
            This holds for everyone in the house. fig sends ListenBrainz an artist’s MusicBrainz
            ID. If your music files have none, fig asks MusicBrainz for it, with the artist’s name
            and titles of up to five of their albums in the library. Nothing is sent about who
            listens, and no plays, ratings, or playlists.
          </p>
        </>
      )}
      {failure && <p role="alert">The setting was not saved. {failure}</p>}
    </fieldset>
  )
}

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
        <SimilarArtists />
      </div>
    </section>
  )
}
