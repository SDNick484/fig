import { useEffect, useRef, useState } from 'preact/hooks'
import type { Track } from '../../api/types'
import { coverUrl } from '../../covers/coverVersion'
import { coversOpen } from '../../layout/panes'
import { setRating, statsOf } from '../../stats/ratings'
import { Menu } from '../../ui/Menu'
import { Stars } from '../../ui/Stars'
import { Score } from './Favorites'
import { day, exactTime, times } from './format'

/** The large cover, over everything. Escape or a tap closes it. */
function CoverOverlay({ trackId, onClose }: { trackId: number; onClose: () => void }) {
  const dialog = useRef<HTMLDivElement>(null)
  const close = useRef(onClose)
  close.current = onClose

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    dialog.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close.current()
      // There is nothing else in the dialog to move to.
      if (event.key === 'Tab') event.preventDefault()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      opener?.focus()
    }
  }, [])

  return (
    <div
      ref={dialog}
      class="fig-music-overlay"
      role="dialog"
      aria-modal="true"
      aria-label="Cover"
      tabIndex={-1}
      onClick={onClose}
    >
      <img src={coverUrl(trackId, 1000)} alt="" />
    </div>
  )
}

function Cover({ trackId }: { trackId: number }) {
  const [large, setLarge] = useState(false)
  const [failed, setFailed] = useState<string>()
  const url = coverUrl(trackId, 300)
  if (failed === url) return <span class="fig-music-cover" />
  return (
    <>
      <button
        type="button"
        class="fig-music-cover"
        aria-label="Show a larger cover"
        onClick={(event) => {
          event.currentTarget.focus() // Safari does not, and the focus returns here.
          setLarge(true)
        }}
      >
        <img src={url} alt="" onError={() => setFailed(url)} />
      </button>
      {large && <CoverOverlay trackId={trackId} onClose={() => setLarge(false)} />}
    </>
  )
}

function Day({ label, at }: { label: string; at: number | null }) {
  if (at === null) return null
  return (
    <>
      <dt>{label}</dt>
      <dd>
        <time dateTime={new Date(at * 1000).toISOString()} title={exactTime(at)}>
          {day(at)}
        </time>
      </dd>
    </>
  )
}

export function NowPlaying({ track }: { track: Track }) {
  const stats = statsOf(track)
  return (
    <section class="fig-box" aria-label="Now playing">
      <h3 class="fig-box-head">Now playing</h3>
      <div class="fig-box-body fig-music-now">
        <Cover key={track.id} trackId={track.id} />
        <div class="fig-music-about">
          <p class="fig-music-title" dir="auto">
            {track.title || 'Unknown'}
          </p>
          <p dir="auto">{track.artist || 'Unknown'}</p>
          <p class="fig-music-by">
            <span dir="auto">{track.album || 'Unknown'}</span>
            {track.year !== null && <span>{track.year}</span>}
          </p>
          <div class="fig-music-rate">
            <Stars value={stats.rating} onChange={(rating) => void setRating(track.id, rating)} />
            {track.album && (
              <Menu
                label="Actions for the song playing"
                items={[
                  {
                    label: 'Change cover',
                    onSelect: () => (coversOpen.value = { trackId: track.id }),
                  },
                ]}
              />
            )}
          </div>
        </div>
        <dl class="fig-music-facts">
          {stats.score !== null && (
            <>
              <dt>Score</dt>
              <dd>
                <Score value={stats.score} />
              </dd>
            </>
          )}
          <dt class="fig-visually-hidden">Play count</dt>
          <dd class="fig-music-plays">
            {stats.playCount ? `Played ${times(stats.playCount, 'time')}` : 'Not played yet'}
          </dd>
          <Day label="Last played" at={stats.lastPlayed} />
          <Day label="First played" at={stats.firstPlayed} />
        </dl>
      </div>
    </section>
  )
}
