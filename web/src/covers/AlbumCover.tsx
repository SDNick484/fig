// One album on the Covers screen: its cover, what is found for it, and the choices.
import { useEffect, useRef, useState } from 'preact/hooks'
import { api, ApiError } from '../api/client'
import type { Track } from '../api/types'
import { Status } from '../context/music/Status'
import { useResource } from '../context/music/useResource'
import { showToast } from '../ui/Toast'
import { coversChanged, coverVersion } from './coverVersion'

export interface CoverAlbum {
  trackId: number
  album: string
  albumArtist: string
  year: number | null
  trackCount: number
  hash: string | null
  source: 'chosen' | 'embedded' | 'folder' | 'fetched' | null
}

interface Candidate {
  id: string
  title: string
  artist: string
  year: number | null
}

interface Found {
  status: 'ok' | 'later' | 'off'
  query: string
  candidates: Candidate[]
}

const SOURCES = {
  chosen: 'Chosen by hand',
  embedded: 'From the music files',
  folder: "From the album's folder",
  fetched: 'Found online',
}

const TYPES = ['image/jpeg', 'image/png', 'image/webp']
/** The server's limits, so that a photo over them is not sent first. */
const MOST_BYTES = 30 * 1024 * 1024
const MOST_PIXELS = 50_000_000

const TOO_LARGE =
  'This image is over 30 MB. Save a smaller copy, such as a screenshot of it, and upload that.'

/** Why the server would refuse the file, as far as the browser can tell. */
async function problemWith(file: File): Promise<string | null> {
  if (file.type && !TYPES.includes(file.type)) {
    return 'This is not a JPEG, PNG, or WebP image. Choose another file.'
  }
  if (file.size > MOST_BYTES) return TOO_LARGE
  if (typeof createImageBitmap !== 'function') return null
  try {
    const image = await createImageBitmap(file)
    const pixels = image.width * image.height
    image.close()
    if (pixels <= MOST_PIXELS) return null
    return 'This image has more than 50 million pixels. Make it smaller, or take a screenshot of it, and upload that.'
  } catch {
    return 'This file cannot be opened as a picture. Choose another file.'
  }
}

const messageOf = (failure: unknown) => {
  if (!(failure instanceof ApiError)) return 'Something went wrong.'
  if (failure.code === 'network') return `${failure.message}. Check the connection.`
  return failure.message
}

/** The album that the track is in, as the list has it, or null when there is none. */
async function findAlbum(trackId: number): Promise<CoverAlbum | null> {
  let tracks: Track[]
  try {
    ;({ tracks } = await api<{ tracks: Track[] }>(`/api/albums/${trackId}/tracks`))
  } catch (failure) {
    if (failure instanceof ApiError && failure.status === 404) return null
    throw failure
  }
  const [first] = tracks
  if (!first) return null
  const { albums } = await api<{ albums: CoverAlbum[] }>(
    `/api/cover-albums?missing=0&filter=${encodeURIComponent(first.album)}`,
  )
  const ids = new Set(tracks.map((track) => track.id))
  return albums.find((album) => ids.has(album.trackId)) ?? null
}

function Picture({ src, alt, none }: { src: string | null; alt: string; none: string }) {
  const [failed, setFailed] = useState<string>()
  if (src === null || failed === src) return <span class="fig-covers-none">{none}</span>
  return <img src={src} alt={alt} loading="lazy" onError={() => setFailed(src)} />
}

interface CandidatesProps {
  trackId: number
  busy: boolean
  onUse: (id: string) => void
}

function Candidates({ trackId, busy, onUse }: CandidatesProps) {
  /** What was typed and sent. null is the server's own words for the album. */
  const [q, setQ] = useState<string | null>(null)
  const [text, setText] = useState<string | null>(null)
  const found = useResource(`${trackId} ${JSON.stringify(q)}`, 0, async () => {
    const query = q === null ? '' : `?q=${encodeURIComponent(q)}`
    return { q, ...(await api<Found>(`/api/albums/${trackId}/cover-candidates${query}`)) }
  })
  // An answer for other words is not shown under these.
  const answer = found.data?.q === q ? found.data : undefined

  if (answer?.status === 'off') {
    return <p>Searching is turned off on this server. You can still upload an image.</p>
  }
  return (
    <section aria-label="Covers found online">
      <form
        class="fig-covers-search"
        onSubmit={(event) => {
          event.preventDefault()
          const next = text?.trim() || null
          if (next === q) found.retry()
          else setQ(next)
        }}
      >
        <input
          type="search"
          aria-label="Search text"
          dir="auto"
          value={text ?? found.data?.query ?? ''}
          onInput={(event) => setText(event.currentTarget.value)}
        />
        <button type="submit" class="fig-button">
          Search
        </button>
      </form>
      <Status of={{ ...found, slow: false }} />
      {!answer && found.error === undefined && found.slow && <p role="status">Searching…</p>}
      {answer?.status === 'later' && (
        <div class="fig-covers-problem" role="alert">
          <span>The search is busy. Try again in a moment.</span>
          <button type="button" class="fig-button" onClick={found.retry}>
            Retry
          </button>
        </div>
      )}
      {answer?.status === 'ok' && answer.candidates.length === 0 && (
        <p role="status">Nothing was found. Change the search text, or upload an image.</p>
      )}
      {answer && (
        <ul class="fig-covers-candidates">
          {answer.candidates.map((one) => (
            <li key={one.id}>
              <Picture
                src={`/api/cover-candidates/${encodeURIComponent(one.id)}`}
                alt={`Cover of ${one.title}`}
                none="No picture"
              />
              <span dir="auto">{one.title}</span>
              <span class="fig-covers-by" dir="auto">
                {[one.artist, one.year].filter(Boolean).join(', ')}
              </span>
              <button
                type="button"
                class="fig-button"
                disabled={busy}
                aria-label={`Use this: ${one.title}, ${[one.artist, one.year].filter(Boolean).join(', ')}`}
                onClick={() => onUse(one.id)}
              >
                Use this
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

interface Problem {
  message: string
  again?: () => void
}

export interface AlbumCoverProps {
  /** Any track of the album. */
  trackId: number
  /** Changes when the list should be read again. */
  version: number
  /** The album is not there any more. */
  onGone: () => void
}

export function AlbumCover({ trackId, version, onGone }: AlbumCoverProps) {
  const [tick, setTick] = useState(0)
  const found = useResource(String(trackId), coverVersion.value + version + tick, () =>
    findAlbum(trackId),
  )
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const album = found.data

  const gone = album === null
  useEffect(() => {
    if (gone) onGone()
    // Once for each time it goes, whatever function the parent hands in.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gone])

  const change = async (send: () => Promise<unknown>, missing: string) => {
    setBusy(true)
    setProblem(null)
    try {
      await send()
      coversChanged()
      showToast('Cover changed')
    } catch (failure) {
      const status = failure instanceof ApiError ? failure.status : 0
      // It may be the album that has gone, which reading it again tells.
      if (status === 404) setTick((n) => n + 1)
      const message =
        status === 404 ? missing : status === 413 ? TOO_LARGE : messageOf(failure)
      const again = status === 0 || status >= 500 ? () => void change(send, missing) : undefined
      setProblem({ message, again })
    } finally {
      setBusy(false)
    }
  }

  const upload = async (chosen: File) => {
    setBusy(true)
    setProblem(null)
    const wrong = await problemWith(chosen)
    if (wrong) {
      setProblem({ message: wrong })
      setBusy(false)
      return
    }
    await change(
      () => api(`/api/albums/${trackId}/cover`, { method: 'PUT', raw: chosen }),
      'The album could not be found.',
    )
  }

  if (album === undefined) return <Status of={found} />
  if (album === null) {
    return (
      <p role="status">
        There is no album here. It may have left the library, or its songs have no album name.
      </p>
    )
  }
  return (
    <div class="fig-covers-album">
      <Status of={found} />
      <div class="fig-covers-now">
        <span class="fig-covers-current">
          <Picture
            src={album.hash && `/api/covers/by-hash/${album.hash}?size=300`}
            alt="Current cover"
            none="No cover"
          />
        </span>
        <div class="fig-covers-about">
          <h3 dir="auto">{album.album}</h3>
          <p dir="auto">{album.albumArtist || 'Unknown'}</p>
          <p class="fig-covers-by">{album.source ? SOURCES[album.source] : 'No cover yet'}</p>
          <div class="fig-covers-actions">
            <button
              type="button"
              class="fig-button"
              disabled={busy}
              onClick={() => file.current?.click()}
            >
              Upload
            </button>
            {album.source === 'chosen' && (
              <button
                type="button"
                class="fig-button"
                disabled={busy}
                onClick={() =>
                  void change(
                    () => api(`/api/albums/${trackId}/cover`, { method: 'DELETE' }),
                    'The album could not be found.',
                  )
                }
              >
                Back to automatic
              </button>
            )}
          </div>
          {/* Types by name, so that an iPad turns a photo into one of them. */}
          <input
            ref={file}
            type="file"
            class="fig-visually-hidden"
            tabIndex={-1}
            aria-label="Image to upload"
            accept={TYPES.join(',')}
            onChange={(event) => {
              const input = event.currentTarget
              const chosen = input.files?.[0]
              input.value = '' // The same file can be picked again.
              if (chosen) void upload(chosen)
            }}
          />
          {busy && <p role="status">Saving…</p>}
          {problem && (
            <div class="fig-covers-problem" role="alert">
              <span>{problem.message}</span>
              {problem.again && (
                <button type="button" class="fig-button" onClick={problem.again}>
                  Try again
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      <Candidates
        trackId={trackId}
        busy={busy}
        onUse={(id) =>
          void change(
            () => api(`/api/albums/${trackId}/cover-candidate`, { method: 'PUT', body: { id } }),
            'That release has no cover image. Choose another one.',
          )
        }
      />
    </div>
  )
}
