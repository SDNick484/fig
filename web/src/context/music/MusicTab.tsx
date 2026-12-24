import { useComputed } from '@preact/signals'
import { api, profileId } from '../../api/client'
import type { AlbumRef, Track } from '../../api/types'
import type { PaneTab } from '../../paneTab'
import { nowPlaying } from '../../player/commands'
import { noteStats, statsMark } from '../../stats/ratings'
import { Albums } from './Albums'
import { Favorites } from './Favorites'
import { Home } from './Home'
import { NowPlaying } from './NowPlaying'
import { statsChanged } from './refresh'
import { Status } from './Status'
import { useResource } from './useResource'
import './MusicTab.css'

interface TrackContext {
  favorites: Track[]
  albums: AlbumRef[]
}

async function loadTrack(trackId: number) {
  const mark = statsMark()
  const [{ tracks }, context] = await Promise.all([
    api<{ tracks: Track[] }>(`/api/tracks?ids=${trackId}`),
    api<TrackContext>(`/api/context/${trackId}`),
  ])
  noteStats([...tracks, ...context.favorites], mark)
  return { track: tracks[0], ...context }
}

/** The server groups a compilation by the track's own artist. */
const contextArtist = (track: Track) =>
  track.albumArtist === 'Various Artists' ? track.artist : track.albumArtist

function Playing({ trackId }: { trackId: number }) {
  const resource = useResource(String(trackId), statsChanged.value, () => loadTrack(trackId))
  const { data } = resource
  const artist = data?.track ? contextArtist(data.track) || 'Unknown' : ''
  return (
    <>
      <Status of={resource} />
      {data &&
        (data.track ? (
          <>
            <NowPlaying track={data.track} />
            <Favorites title={`Favorite tracks by ${artist}`} tracks={data.favorites} show="score" />
            <Albums title={`Other albums by ${artist}`} albums={data.albums} />
          </>
        ) : (
          <p class="fig-empty">This song is no longer in the library.</p>
        ))}
    </>
  )
}

export function MusicTab() {
  // Only the track matters here: the position changes all the time.
  const trackId = useComputed(() => nowPlaying.value?.trackId ?? null).value
  const profile = profileId.value
  // The app is already there behind the question who is listening, and what is shown here is theirs.
  if (profile === null) return <div class="fig-music" />
  return (
    <div class="fig-music">
      {trackId === null ? (
        <Home key={`home ${profile}`} />
      ) : (
        <Playing key={`playing ${profile}`} trackId={trackId} />
      )}
    </div>
  )
}

export const musicTab: PaneTab = { id: 'music', label: 'Music', order: 10, component: MusicTab }
