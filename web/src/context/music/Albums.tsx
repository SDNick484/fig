import { useState } from 'preact/hooks'
import { api } from '../../api/client'
import type { AlbumRef, Track } from '../../api/types'
import { noteStats, statsMark } from '../../stats/ratings'
import { ChevronIcon } from '../../ui/icons'
import { Actions } from './Actions'
import { TrackRow } from './Favorites'
import { times } from './format'
import { statsChanged } from './refresh'
import { Status } from './Status'
import { useResource } from './useResource'

async function albumTracks(coverTrackId: number): Promise<Track[]> {
  const mark = statsMark()
  const { tracks } = await api<{ tracks: Track[] }>(`/api/albums/${coverTrackId}/tracks`)
  noteStats(tracks, mark)
  return tracks
}

function Tracks({ album }: { album: AlbumRef }) {
  const tracks = useResource(String(album.coverTrackId), statsChanged.value, () =>
    albumTracks(album.coverTrackId),
  )
  return (
    <>
      <Status of={tracks} />
      <ul class="fig-music-list fig-music-tracks">
        {tracks.data?.map((track) => (
          <TrackRow
            key={track.id}
            track={track}
            number={track.trackNo}
            by={track.artist === album.albumArtist ? undefined : track.artist}
            end="length"
          />
        ))}
      </ul>
    </>
  )
}

function Album({ album, showArtist }: { album: AlbumRef; showArtist: boolean }) {
  const [open, setOpen] = useState(false)
  const [noCover, setNoCover] = useState(false)
  const about = [
    showArtist ? album.albumArtist || 'Unknown' : null,
    album.year,
    times(album.trackCount, 'track'),
  ]
    .filter((part) => part !== null)
    .join(', ')
  return (
    <li class="fig-music-album">
      <div class="fig-row">
        <button
          type="button"
          class="fig-music-toggle"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <ChevronIcon class="fig-music-chevron" />
          {noCover ? (
            <span class="fig-music-thumb" />
          ) : (
            <img
              class="fig-music-thumb"
              src={`/api/covers/${album.coverTrackId}?size=64`}
              alt=""
              loading="lazy"
              onError={() => setNoCover(true)}
            />
          )}
          <span class="fig-music-name">
            <span dir="auto">{album.album}</span>
            <span class="fig-music-by" dir="auto">
              {about}
            </span>
          </span>
        </button>
        <Actions
          name={album.album}
          ids={async () => (await albumTracks(album.coverTrackId)).map((track) => track.id)}
        />
      </div>
      {open && <Tracks album={album} />}
    </li>
  )
}

export interface AlbumsProps {
  title: string
  albums: AlbumRef[]
  showArtist?: boolean
}

/** A box of albums that open to their tracks, hidden when there are none. */
export function Albums({ title, albums, showArtist = false }: AlbumsProps) {
  if (!albums.length) return null
  return (
    <section class="fig-box" aria-label={title}>
      <h3 class="fig-box-head" dir="auto">
        {title}
      </h3>
      <ul class="fig-music-list fig-music-albums">
        {albums.map((album) => (
          <Album
            key={JSON.stringify([album.albumArtist, album.album])}
            album={album}
            showArtist={showArtist}
          />
        ))}
      </ul>
    </section>
  )
}
