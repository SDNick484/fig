// The song's name in the player bar. A tap on it shows the last ones, for "What was that song?".
import { useLayoutEffect, useRef, useState } from 'preact/hooks'
import type { RadioPlayer } from './player'
import './radio.css'

const time = (at: number) =>
  new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

function Sheet({ radio, onClose }: { radio: RadioPlayer; onClose: () => void }) {
  const sheet = useRef<HTMLDivElement>(null)
  const close = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => close.current?.focus(), [])

  const onKeyDown = (event: KeyboardEvent) => {
    event.stopPropagation()
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
    } else if (event.key === 'Tab') {
      // Only the button and the list, which scrolls by keys, take the focus.
      event.preventDefault()
      const list = sheet.current!.querySelector('ol')!
      ;(document.activeElement === close.current ? list : close.current!).focus()
    }
  }

  return (
    <div class="fig-radio-behind" onClick={(event) => event.target === event.currentTarget && onClose()}>
      <div
        ref={sheet}
        class="fig-radio-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="fig-radio-sheet-title"
        onKeyDown={onKeyDown}
      >
        <header class="fig-pane-header">
          <h2 id="fig-radio-sheet-title">Recent songs</h2>
          <button ref={close} type="button" class="fig-button" onClick={onClose}>
            Close
          </button>
        </header>
        <ol class="fig-radio-names fig-rows" tabIndex={0}>
          {radio.names.value.map(({ title, at }) => (
            <li key={at} class="fig-row">
              <time dateTime={new Date(at).toISOString()}>{time(at)}</time>
              <span dir="auto">{title}</span>
            </li>
          ))}
        </ol>
      </div>
    </div>
  )
}

/** Nothing, when the station has sent no name. */
export function SongName({ radio }: { radio: RadioPlayer }) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const title = radio.shown.value?.title
  if (!title && radio.names.value.length === 0) return null
  return (
    <>
      <button
        ref={button}
        type="button"
        class="fig-radio-name"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <span dir="auto">{title ?? 'Recent songs'}</span>
        {title && <span class="fig-visually-hidden">, recent songs</span>}
      </button>
      {open && (
        <Sheet
          radio={radio}
          onClose={() => {
            setOpen(false)
            button.current?.focus()
          }}
        />
      )}
    </>
  )
}
