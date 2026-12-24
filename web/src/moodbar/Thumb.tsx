import { useEffect, useRef, useState } from 'preact/hooks'
import type { MoodbarStyle, Rgb } from './colors'
import { cachedColors, loadRowColors } from './fetch'
import { useMoodbarCanvas } from './useCanvas'
import './moodbar.css'

const NONE: Rgb[] = []

/** The small moodbar of a playlist row. It asks only while on screen, and never polls. */
export function MoodbarThumb({ trackId, style = 'normal' }: { trackId: number; style?: MoodbarStyle }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [loaded, setLoaded] = useState<{ trackId: number; colors: Rgb[] } | null>(null)
  useMoodbarCanvas(canvas, loaded && loaded.trackId === trackId ? loaded.colors : NONE)

  useEffect(() => {
    let live = true
    let visible = false
    const show = (colors: Rgb[] | null) => {
      if (live && colors) setLoaded({ trackId, colors })
    }
    const load = () => {
      const cached = cachedColors(trackId, style)
      if (cached) show(cached)
      else void loadRowColors(trackId, style, () => live && visible).then(show)
    }

    if (typeof IntersectionObserver === 'undefined') {
      visible = true
      load()
      return () => void (live = false)
    }
    const observer = new IntersectionObserver((entries) => {
      const now = entries[entries.length - 1]?.isIntersecting ?? false
      const appeared = now && !visible
      visible = now
      if (appeared) load()
    })
    observer.observe(canvas.current!)
    return () => {
      live = false
      observer.disconnect()
    }
  }, [trackId, style])

  return <canvas ref={canvas} class="fig-moodbar-thumb" aria-hidden="true" />
}
