import { signal } from '@preact/signals'
import { useRef } from 'preact/hooks'
import type { Track } from '../../api/types'
import type { PaneTab } from '../../paneTab'
import { nowPlaying } from '../../player/commands'
import { TabPanels, TabStrip } from '../../ui/TabStrip'
import { useAnswer, useShown, Waiting } from '../answers'
import './wiki.css'

type About = 'artist' | 'album' | 'title'

interface Article {
  status: 'found' | 'none' | 'later'
  title: string
  extract: string
  url: string
  thumbnailUrl: string | null
  source: string
}

const SUBTABS: { id: About; label: string; noun: string }[] = [
  { id: 'artist', label: 'Artist', noun: 'artist' },
  { id: 'album', label: 'Album', noun: 'album' },
  { id: 'title', label: 'Title', noun: 'song' },
]

const LICENCE = 'https://creativecommons.org/licenses/by-sa/4.0/'

/** The chosen sub-tab. It outlives the tab and the song. */
export const wikiAbout = signal<About>('artist')

/** What an article is about, or '' when the track does not say. */
function nameOf(track: Track, about: About): string {
  if (about === 'artist') return track.artist
  const [name, by] =
    about === 'album'
      ? [track.album, track.albumArtist || track.artist]
      : [track.title, track.artist]
  return name && JSON.stringify([name, by])
}

function Out({ href, children }: { href: string; children: string }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  )
}

function Body({ article, noun }: { article: Article; noun: string }) {
  if (article.status !== 'found') return <p>No article found for this {noun}.</p>
  const { title, extract, url, thumbnailUrl } = article
  // Pictures come from this server only, so that the browser never asks another.
  const picture = thumbnailUrl?.startsWith('/') && !thumbnailUrl.startsWith('//')
  return (
    <>
      {picture && <img class="fig-wiki-picture" src={thumbnailUrl!} alt="" />}
      <h3>{title}</h3>
      {extract
        .split('\n')
        .filter((paragraph) => paragraph.trim())
        .map((paragraph, i) => (
          <p key={i}>{paragraph}</p>
        ))}
      <p class="fig-wiki-credit">
        From Wikipedia, "{url.startsWith('https://') ? <Out href={url}>{title}</Out> : title}",
        licensed under <Out href={LICENCE}>CC BY-SA 4.0</Out>.
      </p>
    </>
  )
}

function Page({ trackId, about }: { trackId: number; about: About }) {
  const shown = useShown()
  const article = useAnswer<Article>(
    `wiki:${trackId}:${about}`,
    `/api/wiki/${trackId}?about=${about}`,
    shown,
  )
  const info = useAnswer<{ tracks: Track[] }>(
    `track:${trackId}`,
    `/api/tracks?ids=${trackId}`,
    shown,
  )
  const track = info.answer?.tracks[0]
  const name = track ? nameOf(track, about) : ''
  const noun = SUBTABS.find((tab) => tab.id === about)!.noun

  // The last article shown. It stays while the next song's is looked up, if both
  // are about the same name (or the new name is not known yet), so that an
  // artist's page does not flash from one of their songs to the next.
  const last = useRef<{ about: About; name: string; article: Article }>()
  const answer = article.answer?.status === 'later' ? undefined : article.answer
  if (answer && name) last.current = { about, name, article: answer }
  const unknown = info.answer === undefined && !info.failed
  const old =
    !article.answer &&
    !article.failed &&
    last.current?.about === about &&
    (unknown || name === last.current.name)
      ? last.current
      : undefined
  const show = answer ?? old?.article

  if (!show) return <Waiting of={article} what="article" />
  return (
    // Keyed by what it is about, so that another article starts at the top.
    <div class="fig-wiki-scroll" key={`${about} ${old?.name ?? name}`}>
      <Body article={show} noun={noun} />
    </div>
  )
}

/** Wikipedia on the artist, the album, and the song that plays. */
export function WikiTab() {
  const trackId = nowPlaying.value?.trackId ?? null
  const about = wikiAbout.value
  return (
    <div class="fig-wiki">
      <TabStrip
        class="fig-tabs fig-wiki-tabs"
        label="Wiki"
        idBase="wiki"
        tabs={SUBTABS}
        selected={about}
        onSelect={(id) => (wikiAbout.value = id as About)}
      />
      <TabPanels
        idBase="wiki"
        ids={SUBTABS.map((tab) => tab.id)}
        selected={about}
        render={() =>
          trackId === null ? (
            <p class="fig-empty">Nothing is playing.</p>
          ) : (
            <Page trackId={trackId} about={about} />
          )
        }
      />
    </div>
  )
}

export const wikiTab: PaneTab = { id: 'wiki', label: 'Wiki', order: 30, component: WikiTab }
