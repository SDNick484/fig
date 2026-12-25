import { useEffect, useRef, useState } from 'preact/hooks'
import type { MoodbarStyle, Rgb } from './colors'
import { watchRowColors } from './fetch'
import { useMoodbarCanvas } from './useCanvas'
import './moodbar.css'

const NONE: Rgb[] = []

/** The small moodbar of a playlist row. It asks only while on screen. */
export function MoodbarThumb({ trackId, style = 'normal' }: { trackId: number; style?: MoodbarStyle }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [loaded, setLoaded] = useState<{ trackId: number; colors: Rgb[] } | null>(null)
  useMoodbarCanvas(canvas, loaded && loaded.trackId === trackId ? loaded.colors : NONE)

  useEffect(() => {
    // Set while the row is on screen.
    let stop: (() => void) | null = null
    const watch = () => watchRowColors(trackId, style, (colors) => setLoaded({ trackId, colors }))
    const leave = () => {
      stop?.()
      stop = null
    }

    if (typeof IntersectionObserver === 'undefined') {
      stop = watch()
      return leave
    }
    const observer = new IntersectionObserver((entries) => {
      if (!(entries[entries.length - 1]?.isIntersecting ?? false)) leave()
      else stop ??= watch()
    })
    observer.observe(canvas.current!)
    return () => {
      observer.disconnect()
      leave()
    }
  }, [trackId, style])

  return <canvas ref={canvas} class="fig-moodbar-thumb" aria-hidden="true" />
}
