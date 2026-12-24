import { useEffect, useRef, useState } from 'preact/hooks'
import type { PaneTab } from '../../paneTab'
import { commands, nowPlaying } from '../../player/commands'
import { useAnswer, useShown, Waiting } from '../answers'
import './lyrics.css'

interface Line {
  ms: number
  text: string
}

interface Lyrics {
  status: 'found' | 'none' | 'later'
  instrumental: boolean
  plain: string
  lines: Line[] | null
  source: string
}

const SOURCES: Record<string, string> = {
  tag: 'Embedded in the file',
  'lrc file': 'File beside the song',
  'text file': 'File beside the song',
  lrclib: 'LRCLIB',
}

/** How long following stays paused after the last scroll by hand. */
const HOLD_MS = 5_000

function Source({ source }: { source: string }) {
  if (!source) return null
  return <p class="fig-lyrics-source">Source: {SOURCES[source] ?? source}</p>
}

/**
 * The index of the last line that has begun, or -1. The player tells the position
 * a few times a second; in between, a timer set for the next line estimates it.
 */
function useLine(lines: Line[], shown: boolean): number {
  const now = nowPlaying.value
  const [index, setIndex] = useState(-1)
  useEffect(() => {
    if (!shown || !now) return
    const told = performance.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    const mark = () => {
      const position = now.positionMs + (now.playing ? performance.now() - told : 0)
      let next = 0
      while (next < lines.length && lines[next]!.ms <= position) next++
      setIndex(next - 1)
      const coming = lines[next]
      if (now.playing && coming) timer = setTimeout(mark, Math.ceil(coming.ms - position))
    }
    mark()
    return () => clearTimeout(timer)
  }, [now, lines, shown])
  return index
}

/** Following is held while the reader scrolls, and for a little after. */
function useHold() {
  const [held, setHeld] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout>>()
  const release = () => {
    clearTimeout(timer.current)
    setHeld(false)
  }
  const hold = () => {
    clearTimeout(timer.current)
    setHeld(true)
    timer.current = setTimeout(() => setHeld(false), HOLD_MS)
  }
  useEffect(() => () => clearTimeout(timer.current), [])
  return { held, hold, release }
}

const reducedMotion = () =>
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** Scrolls the box alone. scrollIntoView would move the whole page as well. */
function scrollBox(box: HTMLElement, element: Element | null, from: number): void {
  const top = element
    ? element.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - from
    : 0
  box.scrollTo?.({ top: Math.max(0, top), behavior: reducedMotion() ? 'instant' : 'smooth' })
}

function Synced({ lines, source, shown }: { lines: Line[]; source: string; shown: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const index = useLine(lines, shown)
  const { held, hold, release } = useHold()
  const [focused, setFocused] = useState<number | null>(null)
  const at = index < 0 ? null : lines[index]!.ms
  // The first of the lines that share the marked time.
  const first = at === null ? -1 : lines.findIndex((line) => line.ms === at)

  useEffect(() => {
    const element = box.current
    if (!element || held || !shown) return
    const line = first < 0 ? null : element.querySelector(`[data-line="${first}"]`)
    scrollBox(element, line, element.clientHeight / 3)
  }, [first, held, shown])

  // One tab stop: the line the arrows are on, or else the marked one.
  const stops = lines.flatMap((line, i) => (line.text.trim() ? [i] : []))
  const stop = focused ?? stops.find((i) => i >= first) ?? stops[0]

  // A press on a line is a tap, which seeks. A finger that then scrolls moves.
  const press = (event: Event) => {
    if (!(event.target as Element).closest('.fig-lyrics-line')) hold()
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'Enter' && event.key !== ' ') hold()
    const from = stops.indexOf(Number((event.target as HTMLElement).dataset.line))
    if (from < 0) return
    const to: Record<string, number> = {
      ArrowUp: from - 1,
      ArrowDown: from + 1,
      Home: 0,
      End: stops.length - 1,
    }
    if (to[event.key] === undefined) return
    event.preventDefault()
    const next = stops[Math.min(Math.max(to[event.key]!, 0), stops.length - 1)]!
    const line = box.current!.querySelector<HTMLElement>(`[data-line="${next}"]`)!
    line.focus({ preventScroll: true })
    const outer = box.current!.getBoundingClientRect()
    const inner = line.getBoundingClientRect()
    if (inner.top < outer.top || inner.bottom > outer.bottom) {
      scrollBox(box.current!, line, box.current!.clientHeight / 3)
    }
  }

  return (
    <div class="fig-lyrics-frame">
      <div
        ref={box}
        class="fig-lyrics-scroll"
        data-testid="lyrics-scroll"
        onPointerDown={press}
        onPointerUp={press}
        onPointerCancel={hold}
        onPointerMove={(event) => event.buttons && hold()}
        onWheel={hold}
        onTouchStart={press}
        onTouchMove={hold}
        onTouchEnd={press}
        onKeyDown={onKeyDown}
      >
        <div
          class="fig-lyrics-lines"
          role="group"
          aria-label="Lyrics"
        >
          {lines.map((line, i) =>
            line.text.trim() ? (
              <button
                key={i}
                type="button"
                class="fig-lyrics-line"
                data-line={i}
                aria-current={line.ms === at ? 'true' : undefined}
                tabIndex={i === stop ? 0 : -1}
                onFocus={() => setFocused(i)}
                onBlur={(event) => {
                  const group = event.currentTarget.parentElement!
                  if (!group.contains(event.relatedTarget as Node | null)) setFocused(null)
                }}
                onClick={() => {
                  release()
                  commands.current.seek(line.ms)
                }}
              >
                {line.text}
              </button>
            ) : (
              <div key={i} class="fig-lyrics-gap" data-testid="lyrics-gap" data-line={i} />
            ),
          )}
        </div>
        <Source source={source} />
      </div>
      {held && (
        <button type="button" class="fig-button fig-lyrics-follow" onClick={release}>
          Follow
        </button>
      )}
    </div>
  )
}

function Words({ lyrics, shown }: { lyrics: Lyrics; shown: boolean }) {
  if (lyrics.status === 'found') {
    if (lyrics.instrumental) {
      return (
        <div class="fig-lyrics-scroll">
          <p>This song is instrumental.</p>
          <Source source={lyrics.source} />
        </div>
      )
    }
    if (lyrics.lines?.length) {
      return <Synced lines={lyrics.lines} source={lyrics.source} shown={shown} />
    }
    if (lyrics.plain) {
      return (
        <div class="fig-lyrics-scroll">
          <div class="fig-lyrics-plain" data-testid="lyrics-plain">
            {lyrics.plain}
          </div>
          <Source source={lyrics.source} />
        </div>
      )
    }
  }
  return <p class="fig-empty">No lyrics found for this song.</p>
}

/** The lyrics of the song that plays. Synced lyrics are marked and followed. */
export function LyricsTab() {
  const shown = useShown()
  const trackId = nowPlaying.value?.trackId ?? null
  const lyrics = useAnswer<Lyrics>(
    trackId === null ? null : `lyrics:${trackId}`,
    `/api/lyrics/${trackId}`,
    shown,
  )
  if (trackId === null) return <p class="fig-empty">Nothing is playing.</p>
  if (!lyrics.answer || lyrics.answer.status === 'later') {
    return <Waiting of={lyrics} what="lyrics" />
  }
  // Keyed, so that a new song starts at the top and following.
  return <Words key={trackId} lyrics={lyrics.answer} shown={shown} />
}

export const lyricsTab: PaneTab = { id: 'lyrics', label: 'Lyrics', order: 20, component: LyricsTab }
