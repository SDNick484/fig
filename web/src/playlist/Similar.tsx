// What the playlist says about the songs that fig picked.
import { useLayoutEffect, useRef } from 'preact/hooks'
import { settingsOpen } from '../layout/panes'
import { player, tracks } from '../player/store'
import { persistedSignal } from '../storage'
import { CloseIcon } from '../ui/icons'
import { whySentence } from './why'
import type { Row } from './working'
import './similar.css'

/** The line about similar artists has been closed on this device. */
export const artistsLineClosed = persistedSignal('fig.similarArtistsLineClosed', false, (value) =>
  typeof value === 'boolean' ? value : undefined,
)

/** Where to turn on what would make the picks better. */
export function ArtistsLine() {
  if (player.similarArtists.value !== 'off' || artistsLineClosed.value) return null
  return (
    <div class="fig-similar-line" role="note" data-below-toast>
      <p>
        For better picks, turn on “Use similar artists from ListenBrainz” in Settings.
      </p>
      <button type="button" class="fig-button" onClick={() => (settingsOpen.value = true)}>
        Settings
      </button>
      <button
        type="button"
        class="fig-icon-button"
        aria-label="Do not show this again"
        onClick={() => (artistsLineClosed.value = true)}
      >
        <CloseIcon />
      </button>
    </div>
  )
}

/** The reasons for one song, over everything. Escape or a tap beside it closes it. */
export function WhySheet({ row, onClose }: { row: Row; onClose: () => void }) {
  const close = useRef<HTMLButtonElement>(null)
  const track = tracks.all.value.get(row.trackId)

  // Before it is painted, so that no key goes to what is behind.
  useLayoutEffect(() => {
    const opener = document.activeElement
    close.current?.focus()
    return () => {
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])

  return (
    <div
      class="fig-similar-behind"
      data-testid="why-behind"
      onClick={(event) => event.target === event.currentTarget && onClose()}
      onKeyDown={(event) => {
        event.stopPropagation()
        if (event.key === 'Escape') {
          event.preventDefault()
          onClose()
        } else if (event.key === 'Tab') {
          // There is nothing else in the sheet to move to.
          event.preventDefault()
          close.current?.focus()
        }
      }}
    >
      <div
        class="fig-similar-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="fig-similar-title"
        tabIndex={-1}
      >
        <header class="fig-pane-header">
          <h2 id="fig-similar-title">Why this song?</h2>
          <button ref={close} type="button" class="fig-icon-button" aria-label="Close" onClick={onClose}>
            <CloseIcon />
          </button>
        </header>
        <div class="fig-similar-body">
          {track && (
            <p class="fig-similar-song">
              <span dir="auto">{track.title}</span>
              {track.artist && (
                <span class="fig-similar-by" dir="auto">
                  {track.artist}
                </span>
              )}
            </p>
          )}
          <ul>
            {row.why?.map((reason, i) => (
              <li key={i}>{whySentence(reason, track?.artist)}</li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  )
}
