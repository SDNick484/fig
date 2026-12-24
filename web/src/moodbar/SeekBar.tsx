import { useEffect, useRef, useState } from 'preact/hooks'
import { ApiError } from '../api/client'
import type { MoodbarStyle, Rgb } from './colors'
import { cacheColors, cachedColors, requestMoodbar } from './fetch'
import { useMoodbarCanvas } from './useCanvas'
import './moodbar.css'

const STEP_MS = 5000
/** After a fault (no network, a server error, or a login that ran out). */
const RETRY_MS = 10_000
const NONE: Rgb[] = []

/** The colors of the current track. Asks until the server has them, or says never. */
function useCurrentColors(trackId: number | null, style: MoodbarStyle): Rgb[] {
  const [loaded, setLoaded] = useState<{ trackId: number; colors: Rgb[] } | null>(null)

  useEffect(() => {
    if (trackId === null) return
    let live = true
    let timer: ReturnType<typeof setTimeout>
    const ask = async () => {
      const cached = cachedColors(trackId, style)
      if (cached) return setLoaded({ trackId, colors: cached })
      try {
        const moodbar = await requestMoodbar(trackId)
        if (!live) return
        if (moodbar.kind === 'pending') timer = setTimeout(() => void ask(), moodbar.retryAfterMs)
        if (moodbar.kind === 'ready') {
          setLoaded({ trackId, colors: cacheColors(trackId, style, moodbar.data) })
        }
      } catch (error) {
        const refused = error instanceof ApiError && [400, 403].includes(error.status)
        if (live && !refused) timer = setTimeout(() => void ask(), RETRY_MS)
      }
    }
    void ask()
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [trackId, style])

  return loaded && loaded.trackId === trackId ? loaded.colors : NONE
}

/** 1:05, or 1:01:05. */
function clock(ms: number): string {
  const total = Math.floor(ms / 1000)
  const [h, m, s] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60]
  const two = (value: number) => String(value).padStart(2, '0')
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}

/** "1 minute 5 seconds", for screen readers. */
function spoken(ms: number): string {
  const total = Math.floor(ms / 1000)
  const parts = [
    [Math.floor(total / 3600), 'hour'],
    [Math.floor(total / 60) % 60, 'minute'],
    [total % 60, 'second'],
  ] as const
  const words = parts
    .filter(([count]) => count > 0)
    .map(([count, unit]) => `${count} ${unit}${count === 1 ? '' : 's'}`)
  return words.join(' ') || '0 seconds'
}

const between = (value: number, max: number) => Math.min(max, Math.max(0, value))

interface Drag {
  pointerId: number
  trackId: number | null
  fraction: number
}

export interface SeekBarProps {
  trackId: number | null
  /** Zero or null when unknown, which disables seeking. */
  lengthMs: number | null
  positionMs: number
  onSeek: (ms: number) => void
  style?: MoodbarStyle
}

/** The moodbar as the seek slider. */
export function SeekBar({ trackId, lengthMs, positionMs, onSeek, style = 'normal' }: SeekBarProps) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useMoodbarCanvas(canvas, useCurrentColors(trackId, style))

  // The ref is what the handlers read, and the state is what is on the screen.
  const dragRef = useRef<Drag | null>(null)
  const [dragState, setDragState] = useState<Drag | null>(null)
  const setDrag = (drag: Drag | null) => {
    dragRef.current = drag
    setDragState(drag)
  }

  const length = trackId === null ? 0 : (lengthMs ?? 0)
  const enabled = length > 0
  // A drag does not outlive its track.
  const drag = enabled && dragState?.trackId === trackId ? dragState : null
  const shownMs = drag ? drag.fraction * length : between(positionMs, length)
  const percent = enabled ? `${(shownMs / length) * 100}%` : '0%'

  const dragging = drag !== null
  useEffect(() => {
    if (!dragging) return
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      setDrag(null)
    }
    window.addEventListener('keydown', escape, true)
    return () => window.removeEventListener('keydown', escape, true)
  }, [dragging])

  /** The drag this event belongs to, if it is still good. */
  const own = (event: PointerEvent) => {
    const current = dragRef.current
    return current?.pointerId === event.pointerId && current.trackId === trackId ? current : null
  }

  const fractionAt = (event: PointerEvent) => {
    const { left, width } = (event.currentTarget as HTMLElement).getBoundingClientRect()
    return width > 0 ? between((event.clientX - left) / width, 1) : 0
  }

  const onKeyDown = (event: KeyboardEvent) => {
    const targets: Record<string, number> = {
      ArrowLeft: positionMs - STEP_MS,
      ArrowDown: positionMs - STEP_MS,
      ArrowRight: positionMs + STEP_MS,
      ArrowUp: positionMs + STEP_MS,
      Home: 0,
      End: length,
    }
    const target = targets[event.key]
    if (!enabled || target === undefined || event.altKey || event.ctrlKey || event.metaKey) return
    event.preventDefault()
    onSeek(between(Math.round(target), length))
  }

  return (
    <div
      class="fig-moodbar-seek"
      role="slider"
      aria-label="Seek"
      aria-disabled={!enabled}
      aria-valuemin={0}
      aria-valuemax={Math.floor(length / 1000)}
      aria-valuenow={Math.floor(shownMs / 1000)}
      aria-valuetext={enabled ? `${spoken(shownMs)} of ${spoken(length)}` : 'No length'}
      tabIndex={enabled ? 0 : -1}
      onKeyDown={onKeyDown}
      onPointerDown={(event) => {
        if (!enabled || event.button !== 0 || own(event) || drag) return
        // The browser's own focus follows, without the ring that focus() would draw.
        // Nothing here can be selected, and touch-action keeps the page still.
        event.currentTarget.setPointerCapture?.(event.pointerId)
        setDrag({ pointerId: event.pointerId, trackId, fraction: fractionAt(event) })
      }}
      onPointerMove={(event) => {
        const current = own(event)
        if (current) setDrag({ ...current, fraction: fractionAt(event) })
      }}
      onPointerUp={(event) => {
        if (!own(event) || !enabled) return
        const fraction = fractionAt(event)
        setDrag(null)
        onSeek(Math.round(fraction * length))
      }}
      onPointerCancel={(event) => {
        if (own(event)) setDrag(null)
      }}
      onLostPointerCapture={(event) => {
        if (own(event)) setDrag(null)
      }}
    >
      <div class="fig-moodbar-bar">
        <canvas ref={canvas} aria-hidden="true" />
      </div>
      {enabled && (
        <>
          <div class="fig-moodbar-line" aria-hidden="true">
            <div class="fig-moodbar-played" style={{ width: percent }} />
          </div>
          <div class="fig-moodbar-head" style={{ left: percent }} aria-hidden="true" />
        </>
      )}
      {drag && (
        // Moved left by its own share of its width, so that it stays inside the bar.
        <span class="fig-moodbar-time" style={{ left: percent, translate: `-${percent} 0` }}>
          {clock(shownMs)}
        </span>
      )}
    </div>
  )
}
