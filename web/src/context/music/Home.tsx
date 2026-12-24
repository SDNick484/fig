import { api } from '../../api/client'
import type { AlbumRef, Track } from '../../api/types'
import { libraryChanged } from '../../collection/store'
import { noteStats, statsMark } from '../../stats/ratings'
import { Albums } from './Albums'
import { Favorites } from './Favorites'
import { statsChanged } from './refresh'
import { Status } from './Status'
import { useResource } from './useResource'

interface HomeContext {
  recent: Track[]
  newest: AlbumRef[]
  favorites: AlbumRef[]
}

/** What the tab shows with nothing playing. */
export function Home() {
  const version = statsChanged.value + libraryChanged.value
  const home = useResource('home', version, async () => {
    const mark = statsMark()
    const answer = await api<HomeContext>('/api/context/home')
    noteStats(answer.recent, mark)
    return answer
  })
  const { data } = home
  return (
    <>
      <Status of={home} />
      {data && (
        <>
          {!data.recent.length && !data.newest.length && !data.favorites.length && (
            <p class="fig-empty">Nothing to show yet. Add some music to the library, and play it.</p>
          )}
          <Favorites title="Recently played" tracks={data.recent} show="artist" />
          <Albums title="Newest albums" albums={data.newest} showArtist />
          <Albums title="Favorite albums" albums={data.favorites} showArtist />
        </>
      )}
    </>
  )
}
