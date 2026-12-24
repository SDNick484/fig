import type { RefObject } from 'preact'
import { useEffect, useState } from 'preact/hooks'
import { useElementSize } from '../ui/useElementSize'
import type { Rgb } from './colors'
import { drawMoodbar } from './draw'

/** Device pixels per CSS pixel, followed as the window moves or is zoomed. */
function usePixelRatio(): number {
  const [ratio, setRatio] = useState(() => window.devicePixelRatio || 1)
  useEffect(() => {
    // The query only matches the present ratio, so it is made again after a change.
    const query = window.matchMedia?.(`(resolution: ${ratio}dppx)`)
    const update = () => setRatio(window.devicePixelRatio || 1)
    query?.addEventListener('change', update)
    return () => query?.removeEventListener('change', update)
  }, [ratio])
  return ratio
}

/** Keep the canvas painted with these colors, one canvas pixel to one of the screen's. */
export function useMoodbarCanvas(ref: RefObject<HTMLCanvasElement>, colors: readonly Rgb[]): void {
  const size = useElementSize(ref)
  const ratio = usePixelRatio()
  const width = Math.round((size?.width ?? 0) * ratio)
  const height = Math.round((size?.height ?? 0) * ratio)

  useEffect(() => {
    const canvas = ref.current
    // Zero while it is hidden or not yet laid out.
    if (!canvas || width === 0 || height === 0) return
    const frame = requestAnimationFrame(() => {
      canvas.width = width
      canvas.height = height
      drawMoodbar(canvas, colors)
    })
    return () => cancelAnimationFrame(frame)
  }, [ref, colors, width, height])
}
