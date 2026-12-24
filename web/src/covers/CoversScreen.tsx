// The Covers screen: which albums lack a cover, and a place to give them one.
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import { Status } from '../context/music/Status'
import { useResource } from '../context/music/useResource'
import { LoginBanner } from '../layout/LoginBanner'
import { coversOpen } from '../layout/panes'
import { CloseIcon } from '../ui/icons'
import { VirtualList } from '../ui/VirtualList'
import { AlbumCover, type CoverAlbum } from './AlbumCover'
import { coversChanged, coverVersion } from './coverVersion'
import './covers.css'

const ROW = 56
const TYPING_MS = 200
const CHECKING_MS = 3000
const LOOKUP_MS = 2000

interface Lookup {
  running: boolean
  done: number
  total: number
  found: number
}

const albumKey = (album: CoverAlbum) => album.trackId

/** Look for missing covers: asks first, then shows how far it is. */
function LookupPanel({ onFound }: { onFound: () => void }) {
  const [lookup, setLookup] = useState<Lookup>()
  const [error, setError] = useState<{ message: string; again: () => void } | null>(null)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [watched, setWatched] = useState(false)
  const latest = useRef(0)
  const timer = useRef<number>()
  const found = useRef<number>()
  // Covers were found that images elsewhere have not heard of.
  const unannounced = useRef(false)

  const announce = () => {
    if (unannounced.current) coversChanged()
    unannounced.current = false
  }

  const ask = async (method: 'GET' | 'POST' | 'DELETE') => {
    const mine = ++latest.current
    clearTimeout(timer.current)
    setError(null)
    try {
      const next = await api<Lookup>('/api/cover-lookup', { method })
      if (mine !== latest.current) return
      setLookup(next)
      if (method === 'POST') {
        found.current = 0
        setWatched(true) // It may have ended by now, or had nothing to do.
      }
      if (found.current !== undefined && next.found > found.current) {
        unannounced.current = true
        onFound()
      }
      found.current = next.found
      if (next.running) {
        setWatched(true)
        timer.current = window.setTimeout(() => void ask('GET'), LOOKUP_MS)
      } else announce()
    } catch (failure) {
      if (mine !== latest.current) return
      const off = failure instanceof ApiError && failure.status === 409
      const message = off
        ? 'Searching is turned off on this server.'
        : failure instanceof ApiError
          ? failure.message
          : 'Something went wrong'
      setError({ message, again: () => void ask(off ? 'GET' : method) })
    }
  }

  useEffect(() => {
    void ask('GET')
    return () => {
      latest.current += 1
      clearTimeout(timer.current)
      announce()
    }
    // Once, when the screen opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const send = async (method: 'POST' | 'DELETE') => {
    setAsking(false)
    setBusy(true)
    await ask(method)
    setBusy(false)
  }

  return (
    <div class="fig-covers-lookup">
      {error && (
        <div class="fig-covers-problem" role="alert">
          <span>{error.message}</span>
          <button type="button" class="fig-button" onClick={error.again}>
            Retry
          </button>
        </div>
      )}
      {lookup?.running ? (
        <div class="fig-covers-running">
          <p role="status">
            Looking: {lookup.done} of {lookup.total}, {lookup.found} found
          </p>
          <progress aria-label="Lookup progress" max={lookup.total || 1} value={lookup.done} />
          <button
            type="button"
            class="fig-button"
            disabled={busy}
            onClick={() => void send('DELETE')}
          >
            Stop
          </button>
        </div>
      ) : asking ? (
        <div role="group" aria-label="Look for missing covers">
          <p>
            fig sends the name and artist of every album without a cover to MusicBrainz. This can
            take a long time, and you can stop it.
          </p>
          <button type="button" class="fig-button" onClick={() => void send('POST')}>
            Start looking
          </button>{' '}
          <button type="button" class="fig-button" onClick={() => setAsking(false)}>
            Cancel
          </button>
        </div>
      ) : (
        <>
          {watched && lookup && (
            <p role="status">
              {lookup.total > 0
                ? `Looked at ${lookup.done} of ${lookup.total}, and found ${lookup.found}.`
                : 'There is no album to look for right now. Those searched for lately are left out.'}
            </p>
          )}
          <button type="button" class="fig-button" disabled={busy} onClick={() => setAsking(true)}>
            Look for missing covers
          </button>
        </>
      )}
    </div>
  )
}

function Thumb({ hash }: { hash: string | null }) {
  const [failed, setFailed] = useState<string>()
  if (hash === null || failed === hash) return <span class="fig-covers-thumb" aria-hidden="true" />
  return (
    <img
      class="fig-covers-thumb"
      src={`/api/covers/by-hash/${hash}?size=64`}
      alt=""
      loading="lazy"
      onError={() => setFailed(hash)}
    />
  )
}

function Screen({ start }: { start: number | undefined }) {
  const root = useRef<HTMLDivElement>(null)
  const close = useRef<HTMLButtonElement>(null)
  const [selected, setSelected] = useState(start ?? null)
  const [all, setAll] = useState(false)
  const [text, setText] = useState('')
  const [filter, setFilter] = useState('')
  const [tick, setTick] = useState(0)
  const again = () => setTick((n) => n + 1)

  // Everything beside the screen is out of reach while it is open.
  useLayoutEffect(() => {
    const before = document.activeElement
    const self = root.current!
    const others = Array.from(self.parentElement?.children ?? []).filter(
      (other) => other !== self && !other.hasAttribute('inert'),
    )
    others.forEach((other) => other.setAttribute('inert', ''))
    close.current?.focus()
    return () => {
      others.forEach((other) => other.removeAttribute('inert'))
      if (before instanceof HTMLElement && before.isConnected) before.focus()
    }
  }, [])

  useEffect(() => {
    const timer = setTimeout(() => setFilter(text.trim()), TYPING_MS)
    return () => clearTimeout(timer)
  }, [text])

  const list = useResource(`${all} ${filter}`, coverVersion.value + tick, async () => ({
    all,
    filter,
    ...(await api<{ checking: boolean; albums: CoverAlbum[] }>(
      `/api/cover-albums?missing=${all ? 0 : 1}&filter=${encodeURIComponent(filter)}`,
    )),
  }))
  const data = list.data

  // Asked again after each answer, so that a slow one is never overtaken.
  useEffect(() => {
    if (!data?.checking) return
    const timer = setTimeout(again, CHECKING_MS)
    return () => clearTimeout(timer)
  }, [data])

  // What the list shows may be for the words before these.
  const current = data !== undefined && data.all === all && data.filter === filter

  return (
    <div
      ref={root}
      class="fig-covers-screen"
      role="dialog"
      aria-modal="true"
      aria-labelledby="fig-covers-title"
      onKeyDown={(event) => {
        if (event.key === 'Escape') coversOpen.value = null
      }}
    >
      <header class="fig-pane-header">
        <h2 id="fig-covers-title">Covers</h2>
        <button
          ref={close}
          type="button"
          class="fig-icon-button"
          aria-label="Close covers"
          onClick={() => (coversOpen.value = null)}
        >
          <CloseIcon />
        </button>
      </header>
      <LoginBanner />
      <div class="fig-covers-body" data-album={selected === null ? undefined : ''}>
        <div class="fig-covers-side">
          <div class="fig-covers-tools">
            <input
              type="search"
              aria-label="Filter albums"
              placeholder="Filter by album or artist"
              dir="auto"
              value={text}
              onInput={(event) => setText(event.currentTarget.value)}
            />
            <label class="fig-covers-all">
              <input type="checkbox" checked={all} onChange={() => setAll(!all)} />
              Show all albums
            </label>
            <LookupPanel onFound={again} />
            {data?.checking && (
              <p role="status">Still looking through the albums. More may appear.</p>
            )}
            <Status of={list} />
            {current && (
              <p class="fig-covers-count">
                {data.albums.length > 0
                  ? `${data.albums.length.toLocaleString('en-US')} ${data.albums.length === 1 ? 'album' : 'albums'}${all ? '' : ' without a cover'}`
                  : data.checking
                    ? ''
                    : filter
                      ? 'No album matches.'
                      : all
                        ? 'There are no albums.'
                        : 'Every album has a cover.'}
              </p>
            )}
          </div>
          <div class="fig-covers-list">
            <VirtualList
              // Other words start at the top.
              key={`${data?.all} ${data?.filter}`}
              label="Albums"
              items={data?.albums ?? []}
              rowHeight={ROW}
              rowKey={albumKey}
              onActivate={(album) => setSelected(album.trackId)}
              renderRow={(album, _index, active) => (
                <button
                  type="button"
                  class="fig-row fig-covers-row"
                  tabIndex={active ? 0 : -1}
                  aria-current={selected === album.trackId ? 'true' : undefined}
                  onClick={() => setSelected(album.trackId)}
                >
                  <Thumb hash={album.hash} />
                  <span class="fig-covers-name">
                    <span dir="auto">{album.album}</span>
                    <span class="fig-covers-by" dir="auto">
                      {[album.albumArtist || 'Unknown', album.year].filter(Boolean).join(', ')}
                    </span>
                  </span>
                </button>
              )}
            />
          </div>
        </div>
        <div class="fig-covers-detail fig-scroll">
          {selected === null ? (
            <p class="fig-empty">Choose an album to see its cover.</p>
          ) : (
            <>
              <button
                type="button"
                class="fig-button fig-covers-back"
                onClick={() => setSelected(null)}
              >
                Back to albums
              </button>
              <AlbumCover key={selected} trackId={selected} version={tick} onGone={again} />
            </>
          )}
        </div>
      </div>
    </div>
  )
}

export function CoversScreen() {
  const open = coversOpen.value
  return open ? <Screen start={open.trackId} /> : null
}
